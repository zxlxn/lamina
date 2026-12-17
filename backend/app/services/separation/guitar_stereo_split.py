from __future__ import annotations

import gc
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy.signal import istft, stft

from app.services.separation.base import decode_audio_stereo_f32, write_stem_wav_atomic


@dataclass(slots=True)
class GuitarStereoSplitResult:
    is_stereo_split: bool
    side_mid_ratio: float
    pan_std: float
    guitar_left_path: Path | None
    guitar_right_path: Path | None


def split_stereo_guitar_audio(
    guitar_wav: Path,
    output_dir: Path,
    ffmpeg_bin: str = "ffmpeg",
    side_mid_thresh: float = 0.18,
    pan_std_thresh: float = 0.18,
) -> GuitarStereoSplitResult:
    """Separate dual-panned stereo guitar.wav into guitar_left.wav and guitar_right.wav via Soft Wiener panning masks."""
    left_out = output_dir / "guitar_left.wav"
    right_out = output_dir / "guitar_right.wav"

    def _clear_stale() -> None:
        left_out.unlink(missing_ok=True)
        right_out.unlink(missing_ok=True)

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

        nperseg = 2048
        noverlap = 1536
        _f, _t, z_l = stft(left, fs=44100, nperseg=nperseg, noverlap=noverlap)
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

        if (
            side_mid_ratio < side_mid_thresh
            or pan_std < pan_std_thresh
            or not has_dual_sides
        ):
            _clear_stale()
            return GuitarStereoSplitResult(
                False,
                round(side_mid_ratio, 4),
                round(pan_std, 4),
                None,
                None,
            )

        eps = 1e-12
        denom = mag_l2 + mag_r2 + eps
        mask_l = mag_l2 / denom
        mask_r = mag_r2 / denom

        # Reconstruct stereo stems preserving natural spatial placement
        _, l_ch_l = istft(z_l * mask_l, fs=44100, nperseg=nperseg, noverlap=noverlap)
        _, l_ch_r = istft(z_r * mask_l, fs=44100, nperseg=nperseg, noverlap=noverlap)
        _, r_ch_l = istft(z_l * mask_r, fs=44100, nperseg=nperseg, noverlap=noverlap)
        _, r_ch_r = istft(z_r * mask_r, fs=44100, nperseg=nperseg, noverlap=noverlap)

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
        )
    finally:
        del stereo
        gc.collect()
