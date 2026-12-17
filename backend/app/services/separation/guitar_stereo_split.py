from __future__ import annotations

import gc
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
from scipy.signal import istft, stft

from app.schemas import GuitarMixArchetype
from app.services.instrument_detector import classify_guitar_mix_archetype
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
    archetype: GuitarMixArchetype = "unified"
    lr_fullpitch_corr: float = 0.0
    lr_centroid_diff_hz: float = 0.0
    mid_lead_excess: float = 0.0


def split_stereo_guitar_audio(
    guitar_wav: Path,
    output_dir: Path,
    ffmpeg_bin: str = "ffmpeg",
    side_mid_thresh: float = 0.14,
    pan_std_thresh: float = 0.14,
    guitar_count: int | None = None,
) -> GuitarStereoSplitResult:
    """Layer-1 stereo guitar audio split for panned_twin (3-Zone L/C/R) and wide_rhythm_center_lead (M/S)."""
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
        mix_info = classify_guitar_mix_archetype(left, right, 44100)

        if mix_info.archetype == "unified":
            _clear_stale()
            return GuitarStereoSplitResult(
                is_stereo_split=False,
                side_mid_ratio=mix_info.side_mid_ratio,
                pan_std=mix_info.pan_std,
                guitar_left_path=None,
                guitar_right_path=None,
                archetype="unified",
                lr_chroma_corr=mix_info.lr_fullpitch_corr,
                lr_fullpitch_corr=mix_info.lr_fullpitch_corr,
                lr_centroid_diff_hz=mix_info.lr_centroid_diff_hz,
                mid_lead_excess=mix_info.mid_lead_excess,
                lr_onset_agreement=mix_info.lr_onset_agreement,
            )

        nperseg = 2048
        noverlap = 1536
        freqs, _t, z_l = stft(left, fs=44100, nperseg=nperseg, noverlap=noverlap)
        _f2, _t2, z_r = stft(right, fs=44100, nperseg=nperseg, noverlap=noverlap)

        eps = 1e-12
        n_samples = stereo.shape[1]

        if mix_info.archetype == "wide_rhythm_center_lead":
            # Extract Center-Lead (>=300Hz where |Z_mid|^2 exceeds |Z_side|^2) vs Side-Rhythm
            z_mid = 0.5 * (z_l + z_r)
            z_side = 0.5 * (z_l - z_r)
            mid_p = np.abs(z_mid) ** 2
            side_p = np.abs(z_side) ** 2

            high_weight = np.clip((freqs - 250.0) / 150.0, 0.0, 1.0)[:, None].astype(
                np.float32
            )
            excess_mask = np.clip((mid_p - side_p) / (mid_p + eps), 0.0, 1.0)
            lead_mid_mask = excess_mask * high_weight

            z_lead = z_mid * lead_mid_mask
            z_rhy_mid = z_mid * (1.0 - lead_mid_mask)
            z_rhy_l = z_rhy_mid + z_side
            z_rhy_r = z_rhy_mid - z_side

            _, lead_wave = istft(z_lead, fs=44100, nperseg=nperseg, noverlap=noverlap)
            _, rhy_l = istft(z_rhy_l, fs=44100, nperseg=nperseg, noverlap=noverlap)
            _, rhy_r = istft(z_rhy_r, fs=44100, nperseg=nperseg, noverlap=noverlap)

            lead_seg = lead_wave[:n_samples]
            left_stereo = np.stack([lead_seg, lead_seg], axis=0).astype(np.float32)
            right_stereo = np.stack(
                [rhy_l[:n_samples], rhy_r[:n_samples]], axis=0
            ).astype(np.float32)

            write_stem_wav_atomic(left_out, left_stereo, samplerate=44100)
            write_stem_wav_atomic(right_out, right_stereo, samplerate=44100)

            return GuitarStereoSplitResult(
                is_stereo_split=True,
                side_mid_ratio=mix_info.side_mid_ratio,
                pan_std=mix_info.pan_std,
                guitar_left_path=left_out,
                guitar_right_path=right_out,
                lead_side="left",
                center_solo_ratio=mix_info.mid_lead_excess,
                lr_chroma_corr=mix_info.lr_fullpitch_corr,
                lr_onset_agreement=mix_info.lr_onset_agreement,
                archetype="wide_rhythm_center_lead",
                lr_fullpitch_corr=mix_info.lr_fullpitch_corr,
                lr_centroid_diff_hz=mix_info.lr_centroid_diff_hz,
                mid_lead_excess=mix_info.mid_lead_excess,
            )

        # Type B: panned_twin -> 3-Zone Azimuth decomposition (Left / Center-Solo / Right)
        mag_l2 = np.abs(z_l) ** 2
        mag_r2 = np.abs(z_r) ** 2
        tf_tot = mag_l2 + mag_r2
        denom = tf_tot + eps

        center_pow = np.clip(2.0 * np.real(z_l * np.conj(z_r)), 0.0, denom)
        mask_c = np.clip(center_pow / denom, 0.0, 1.0)
        side_rem = 1.0 - mask_c

        mask_l_side = side_rem * (mag_l2 / denom)
        mask_r_side = side_rem * (mag_r2 / denom)

        frame_tot = np.sum(tf_tot, axis=0)
        active_frames = frame_tot > (float(np.max(frame_tot)) * 1e-3 + eps)
        full_band = (freqs >= 75.0) & (freqs <= 5500.0)
        solo_band = (freqs >= 320.0) & (freqs <= 4500.0)

        c_frame_sum = np.sum(center_pow, axis=0) + eps
        center_dom = c_frame_sum / (frame_tot + eps)
        c_full = np.sum(center_pow[full_band, :], axis=0) + eps
        c_solo = np.sum(center_pow[solo_band, :], axis=0)
        high_reg_ratio = c_solo / c_full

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
        if raw_solo.size >= 5:
            kernel = np.ones(5, dtype=np.int32)
            counts = np.convolve(raw_solo.astype(np.int32), kernel, mode="same")
            solo_frames = (counts >= 2) & active_frames
        else:
            solo_frames = raw_solo

        center_solo_ratio = (
            float(np.mean(solo_frames[active_frames])) if np.any(active_frames) else 0.0
        )

        dual_split_ok = mix_info.side_mid_ratio >= side_mid_thresh and (
            mix_info.pan_std >= pan_std_thresh
            or mix_info.has_dual_sides
            or mix_info.lr_centroid_diff_hz >= 220.0
        )
        center_solo_split_ok = center_solo_ratio >= 0.08 and mix_info.side_mid_ratio >= 0.12
        if not dual_split_ok and not center_solo_split_ok:
            _clear_stale()
            return GuitarStereoSplitResult(
                is_stereo_split=False,
                side_mid_ratio=mix_info.side_mid_ratio,
                pan_std=mix_info.pan_std,
                guitar_left_path=None,
                guitar_right_path=None,
                lead_side="left",
                center_solo_ratio=round(center_solo_ratio, 4),
                lr_chroma_corr=mix_info.lr_fullpitch_corr,
                lr_onset_agreement=mix_info.lr_onset_agreement,
                archetype="panned_twin",
                lr_fullpitch_corr=mix_info.lr_fullpitch_corr,
                lr_centroid_diff_hz=mix_info.lr_centroid_diff_hz,
                mid_lead_excess=mix_info.mid_lead_excess,
            )

        l_side_pow = np.sum(mask_l_side * mag_l2, axis=1)
        r_side_pow = np.sum(mask_r_side * mag_r2, axis=1)
        l_cent = float(np.sum(freqs * l_side_pow) / (np.sum(l_side_pow) + eps))
        r_cent = float(np.sum(freqs * r_side_pow) / (np.sum(r_side_pow) + eps))
        lead_side: Literal["left", "right"] = (
            "right" if r_cent > l_cent * 1.05 else "left"
        )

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
            side_mid_ratio=mix_info.side_mid_ratio,
            pan_std=mix_info.pan_std,
            guitar_left_path=left_out,
            guitar_right_path=right_out,
            lead_side=lead_side,
            center_solo_ratio=round(center_solo_ratio, 4),
            lr_chroma_corr=mix_info.lr_fullpitch_corr,
            lr_onset_agreement=mix_info.lr_onset_agreement,
            archetype="panned_twin",
            lr_fullpitch_corr=mix_info.lr_fullpitch_corr,
            lr_centroid_diff_hz=mix_info.lr_centroid_diff_hz,
            mid_lead_excess=mix_info.mid_lead_excess,
        )
    finally:
        del stereo
        gc.collect()
