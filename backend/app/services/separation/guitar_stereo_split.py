from __future__ import annotations

import gc
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
from scipy.signal import istft, stft

from app.services.instrument_detector import compute_lr_guitar_similarity
from app.services.separation.base import decode_audio_stereo_f32, write_stem_wav_atomic


@dataclass(slots=True)
class GuitarStereoSplitResult:
    is_stereo_split: bool
    side_mid_ratio: float
    pan_std: float
    guitar_left_path: Path | None
    guitar_right_path: Path | None
    lead_side: Literal["left", "right"] = "left"
    center_solo_ratio: float = 0.0
    lr_chroma_corr: float = 0.0
    lr_onset_agreement: float = 0.0


def split_stereo_guitar_audio(
    guitar_wav: Path,
    output_dir: Path,
    ffmpeg_bin: str = "ffmpeg",
    side_mid_thresh: float = 0.18,
    pan_std_thresh: float = 0.18,
    guitar_count: int | None = None,
) -> GuitarStereoSplitResult:
    """Split stereo guitar.wav into dual tracks using 3-Zone (Left/Center/Right) azimuth + solo routing."""
    left_out = output_dir / "guitar_left.wav"
    right_out = output_dir / "guitar_right.wav"

    def _clear_stale() -> None:
        left_out.unlink(missing_ok=True)
        right_out.unlink(missing_ok=True)

    if guitar_count is not None and guitar_count < 2:
        _clear_stale()
        return GuitarStereoSplitResult(False, 0.0, 0.0, None, None)

    if not guitar_wav.exists():
        _clear_stale()
        return GuitarStereoSplitResult(False, 0.0, 0.0, None, None)

    stereo: np.ndarray | None = None
    try:
        stereo = decode_audio_stereo_f32(
            guitar_wav, target_sr=44100, ffmpeg_bin=ffmpeg_bin
        )
        if stereo.shape[0] < 2 or stereo.shape[1] < 4096:
            _clear_stale()
            return GuitarStereoSplitResult(False, 0.0, 0.0, None, None)

        left = stereo[0]
        right = stereo[1]
        mid = 0.5 * (left + right)
        side = 0.5 * (left - right)

        mid_rms = float(np.sqrt(np.mean(np.square(mid, dtype=np.float32))))
        side_rms = float(np.sqrt(np.mean(np.square(side, dtype=np.float32))))
        side_mid_ratio = side_rms / (mid_rms + 1e-8)

        max_sim_samples = int(45.0 * 44100)
        lr_chroma_corr, lr_onset_agreement = compute_lr_guitar_similarity(
            left[:max_sim_samples], right[:max_sim_samples], 44100
        )
        if lr_chroma_corr >= 0.72 or lr_onset_agreement >= 0.70:
            _clear_stale()
            return GuitarStereoSplitResult(
                False,
                round(side_mid_ratio, 4),
                0.0,
                None,
                None,
                lr_chroma_corr=round(lr_chroma_corr, 4),
                lr_onset_agreement=round(lr_onset_agreement, 4),
            )

        nperseg = 2048
        noverlap = 1536
        freqs, _t, z_l = stft(left, fs=44100, nperseg=nperseg, noverlap=noverlap)
        _f2, _t2, z_r = stft(right, fs=44100, nperseg=nperseg, noverlap=noverlap)

        mag_l2 = np.abs(z_l) ** 2
        mag_r2 = np.abs(z_r) ** 2

        tf_tot = mag_l2 + mag_r2
        active_tf = tf_tot > (float(np.max(tf_tot)) * 1e-4 + 1e-12)
        if not np.any(active_tf):
            _clear_stale()
            return GuitarStereoSplitResult(
                False, round(side_mid_ratio, 4), 0.0, None, None
            )

        tf_pan = (mag_r2[active_tf] - mag_l2[active_tf]) / (
            tf_tot[active_tf] + 1e-12
        )
        weights = tf_tot[active_tf]
        weights = weights / (float(np.sum(weights)) + 1e-12)
        pan_mean = float(np.sum(tf_pan * weights))
        pan_var = float(np.sum(weights * ((tf_pan - pan_mean) ** 2)))
        pan_std = float(np.sqrt(max(0.0, pan_var)))

        left_share = float(np.sum(weights[tf_pan <= -0.15]))
        right_share = float(np.sum(weights[tf_pan >= 0.15]))
        has_dual_sides = left_share >= 0.12 and right_share >= 0.12

        eps = 1e-12
        denom = tf_tot + eps

        # 3-Zone Azimuth decomposition: Coherent Center + Left Side + Right Side
        center_pow = np.clip(2.0 * np.real(z_l * np.conj(z_r)), 0.0, denom)
        mask_c = np.clip(center_pow / denom, 0.0, 1.0)
        side_rem = 1.0 - mask_c

        mask_l_side = side_rem * (mag_l2 / denom)
        mask_r_side = side_rem * (mag_r2 / denom)

        # Detect Center-Solo frames: high center dominance + high-register tonal melody
        frame_tot = np.sum(tf_tot, axis=0)
        active_frames = frame_tot > (float(np.max(frame_tot)) * 1e-3 + eps)
        full_band = (freqs >= 75.0) & (freqs <= 5500.0)
        solo_band = (freqs >= 320.0) & (freqs <= 4500.0)

        c_frame_sum = np.sum(center_pow, axis=0) + eps
        center_dom = c_frame_sum / (frame_tot + eps)

        c_full = np.sum(center_pow[full_band, :], axis=0) + eps
        c_solo = np.sum(center_pow[solo_band, :], axis=0)
        high_reg_ratio = c_solo / c_full

        # Peak concentration on center guitar band distinguishes single-note solo from strumming chords
        c_band_pow = center_pow[full_band, :]
        top_k = min(6, c_band_pow.shape[0])
        if top_k > 0:
            part_top = np.partition(c_band_pow, -top_k, axis=0)[-top_k:, :]
            tonality = np.sum(part_top, axis=0) / c_full
        else:
            tonality = np.zeros_like(center_dom)

        raw_solo = (
            active_frames
            & (center_dom >= 0.35)
            & (high_reg_ratio >= 0.50)
            & (tonality >= 0.22)
        )

        # Temporal 5-frame smoothing (>= 2 of 5 neighbors) so solo phrases stay stable
        if raw_solo.size >= 5:
            kernel = np.ones(5, dtype=np.int32)
            counts = np.convolve(raw_solo.astype(np.int32), kernel, mode="same")
            solo_frames = (counts >= 2) & active_frames
        else:
            solo_frames = raw_solo

        center_solo_ratio = (
            float(np.mean(solo_frames[active_frames])) if np.any(active_frames) else 0.0
        )

        dual_split_ok = (
            side_mid_ratio >= side_mid_thresh
            and pan_std >= pan_std_thresh
            and has_dual_sides
        )
        center_solo_split_ok = center_solo_ratio >= 0.08 and side_mid_ratio >= 0.12
        if not dual_split_ok and not center_solo_split_ok:
            _clear_stale()
            return GuitarStereoSplitResult(
                False,
                round(side_mid_ratio, 4),
                round(pan_std, 4),
                None,
                None,
                lead_side="left",
                center_solo_ratio=round(center_solo_ratio, 4),
                lr_chroma_corr=round(lr_chroma_corr, 4),
                lr_onset_agreement=round(lr_onset_agreement, 4),
            )

        # Choose lead_side via side spectral centroid (or default left on tie)
        l_side_pow = np.sum(mask_l_side * mag_l2, axis=1)
        r_side_pow = np.sum(mask_r_side * mag_r2, axis=1)
        l_cent = float(np.sum(freqs * l_side_pow) / (np.sum(l_side_pow) + eps))
        r_cent = float(np.sum(freqs * r_side_pow) / (np.sum(r_side_pow) + eps))
        lead_side: Literal["left", "right"] = (
            "right" if r_cent > l_cent * 1.05 else "left"
        )

        # Route Center-Solo exclusively to lead_side (attenuated on rhythm_side); split non-solo evenly
        n_frames = tf_tot.shape[1]
        c_weight_left = np.full((1, n_frames), 0.5, dtype=np.float32)
        c_weight_right = np.full((1, n_frames), 0.5, dtype=np.float32)
        if np.any(solo_frames):
            if lead_side == "left":
                c_weight_left[0, solo_frames] = 1.0
                c_weight_right[0, solo_frames] = 0.05
            else:
                c_weight_left[0, solo_frames] = 0.05
                c_weight_right[0, solo_frames] = 1.0

        mask_left = np.clip(mask_l_side + c_weight_left * mask_c, 0.0, 1.0)
        mask_right = np.clip(mask_r_side + c_weight_right * mask_c, 0.0, 1.0)

        _, l_ch_l = istft(z_l * mask_left, fs=44100, nperseg=nperseg, noverlap=noverlap)
        _, l_ch_r = istft(z_r * mask_left, fs=44100, nperseg=nperseg, noverlap=noverlap)
        _, r_ch_l = istft(z_l * mask_right, fs=44100, nperseg=nperseg, noverlap=noverlap)
        _, r_ch_r = istft(z_r * mask_right, fs=44100, nperseg=nperseg, noverlap=noverlap)

        n_samples = stereo.shape[1]
        left_stereo = np.stack(
            [l_ch_l[:n_samples], l_ch_r[:n_samples]], axis=0
        ).astype(np.float32)
        right_stereo = np.stack(
            [r_ch_l[:n_samples], r_ch_r[:n_samples]], axis=0
        ).astype(np.float32)

        write_stem_wav_atomic(left_out, left_stereo, samplerate=44100)
        write_stem_wav_atomic(right_out, right_stereo, samplerate=44100)

        return GuitarStereoSplitResult(
            is_stereo_split=True,
            side_mid_ratio=round(side_mid_ratio, 4),
            pan_std=round(pan_std, 4),
            guitar_left_path=left_out,
            guitar_right_path=right_out,
            lead_side=lead_side,
            center_solo_ratio=round(center_solo_ratio, 4),
            lr_chroma_corr=round(lr_chroma_corr, 4),
            lr_onset_agreement=round(lr_onset_agreement, 4),
        )
    finally:
        del stereo
        gc.collect()
