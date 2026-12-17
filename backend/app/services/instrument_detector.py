from __future__ import annotations

import math
from collections.abc import Mapping
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import stft

from app.schemas import InstrumentPresenceReport, STEM_NAMES, StemName, StemPresenceInfo
from app.services.separation.base import decode_audio_stereo_f32


def _load_decimated_stereo(
    path: Path,
    ffmpeg_bin: str = "ffmpeg",
) -> tuple[np.ndarray, int]:
    """Fast load (~22.05kHz stereo) for lightweight stem presence analysis."""
    try:
        data, sr = sf.read(str(path), dtype="float32", always_2d=True)
        stereo = data.T
    except Exception:
        stereo = decode_audio_stereo_f32(path, target_sr=44100, ffmpeg_bin=ffmpeg_bin)
        sr = 44100

    if stereo.shape[0] == 1:
        stereo = np.vstack([stereo[0], stereo[0]])
    elif stereo.shape[0] > 2:
        stereo = stereo[:2]

    if sr > 30000:
        stereo = stereo[:, ::2]
        sr = sr // 2
    return np.ascontiguousarray(stereo, dtype=np.float32), int(sr)


def _compute_active_ratio(mono: np.ndarray, sr: int, mix_rms: float) -> tuple[float, np.ndarray]:
    frame_len = max(256, int(0.5 * sr))
    if mono.size == 0:
        return 0.0, np.zeros(0, dtype=bool)
    n_frames = max(1, mono.size // frame_len)
    trimmed = mono[: n_frames * frame_len].reshape(n_frames, frame_len)
    frame_rms = np.sqrt(np.mean(np.square(trimmed, dtype=np.float32), axis=1))
    thresh = max(0.004, 0.08 * mix_rms)
    active = frame_rms > thresh
    return float(np.mean(active)), active


def _analyze_spectral_bleed(
    mono: np.ndarray,
    sr: int,
    active_frames: np.ndarray,
) -> tuple[float, float, float, float]:
    """Return (voice_band_ratio, high_bleed_ratio, voice_flatness, harmonic_mid_ratio)."""
    frame_len = max(256, int(0.5 * sr))
    if active_frames.size > 0 and np.any(active_frames):
        chunks = [
            mono[i * frame_len : (i + 1) * frame_len]
            for i, flag in enumerate(active_frames)
            if flag
        ]
        sample_y = np.concatenate(chunks) if chunks else mono
    else:
        sample_y = mono

    # Cap to 24s so analysis stays well under 0.5s
    max_samples = int(24.0 * sr)
    if sample_y.size > max_samples:
        sample_y = sample_y[:max_samples]
    if sample_y.size < 1024:
        return 0.0, 0.0, 1.0, 0.0

    freqs, _t, z = stft(sample_y, fs=sr, nperseg=1024, noverlap=768)
    power = np.mean(np.abs(z) ** 2, axis=1)
    eps = 1e-12

    full_mask = (freqs >= 60.0) & (freqs <= min(10000.0, sr * 0.48))
    voice_mask = (freqs >= 300.0) & (freqs <= 3400.0)
    high_mask = (freqs >= 4500.0) & (freqs <= min(10000.0, sr * 0.48))
    piano_mid_mask = (freqs >= 160.0) & (freqs <= 4200.0)

    e_full = float(np.sum(power[full_mask])) + eps
    e_voice = float(np.sum(power[voice_mask]))
    e_high = float(np.sum(power[high_mask]))
    e_piano_mid = float(np.sum(power[piano_mid_mask]))

    voice_pow = power[voice_mask] + eps
    # Spectral flatness on magnitude sqrt(power)
    voice_mag = np.sqrt(voice_pow)
    flatness = float(
        math.exp(float(np.mean(np.log(voice_mag)))) / (float(np.mean(voice_mag)) + eps)
    )
    return (
        e_voice / e_full,
        e_high / e_full,
        flatness,
        e_piano_mid / e_full,
    )


def _moving_average_time(mat: np.ndarray, width: int = 3) -> np.ndarray:
    """Smooth (bins, frames) matrix across time frames to tolerate micro-timing offsets."""
    if mat.shape[1] < width or width <= 1:
        return mat
    kernel = np.ones((1, width), dtype=np.float32) / float(width)
    pad_l = width // 2
    pad_r = width - 1 - pad_l
    padded = np.pad(mat, ((0, 0), (pad_l, pad_r)), mode="edge")
    # 1D box filter along axis 1
    out = np.zeros_like(mat, dtype=np.float32)
    for offset in range(width):
        out += padded[:, offset : offset + mat.shape[1]] * kernel[0, offset]
    return out


def _pick_onset_peaks(
    flux: np.ndarray,
    frame_sec: float,
    ref_energy: float,
    min_spacing_s: float = 0.08,
) -> list[float]:
    if flux.size < 5 or ref_energy <= 1e-8:
        return []
    mean_v = float(np.mean(flux))
    std_v = float(np.std(flux))
    max_v = float(np.max(flux))
    # Ignore stationary windowing ripples on continuous sustained tones
    if max_v <= 1e-8 or max_v < 0.06 * ref_energy:
        return []
    thresh = max(mean_v + 1.5 * std_v, 0.15 * max_v, 0.04 * ref_energy)
    min_gap_frames = max(1, int(round(min_spacing_s / max(frame_sec, 1e-4))))
    peaks: list[int] = []
    for idx in range(1, flux.size - 1):
        val = float(flux[idx])
        if val <= thresh:
            continue
        if val >= float(flux[idx - 1]) and val >= float(flux[idx + 1]):
            if peaks and (idx - peaks[-1]) < min_gap_frames:
                if val > float(flux[peaks[-1]]):
                    peaks[-1] = idx
            else:
                peaks.append(idx)
    return [p * frame_sec for p in peaks]


def compute_lr_guitar_similarity(
    left: np.ndarray,
    right: np.ndarray,
    sr: int,
) -> tuple[float, float]:
    """Return (lr_chroma_corr, lr_onset_agreement) to distinguish double-tracking from dual guitars."""
    n_samples = min(left.size, right.size)
    if n_samples < 4096 or sr <= 0:
        return 0.0, 0.0

    nperseg = 4096 if sr >= 32000 else 2048
    noverlap = (nperseg * 3) // 4
    hop = nperseg - noverlap
    frame_sec = hop / float(sr)

    freqs, _t, z_l = stft(left[:n_samples], fs=sr, nperseg=nperseg, noverlap=noverlap)
    _f2, _t2, z_r = stft(right[:n_samples], fs=sr, nperseg=nperseg, noverlap=noverlap)

    band_mask = (freqs >= 75.0) & (freqs <= 4500.0)
    if not np.any(band_mask):
        return 0.0, 0.0

    z_l_band = z_l[band_mask]
    z_r_band = z_r[band_mask]
    tf_tot = (np.abs(z_l_band) ** 2 + np.abs(z_r_band) ** 2).astype(np.float32)
    diff_pow = (np.abs(z_l_band - z_r_band) ** 2).astype(np.float32)
    total_band_pow = float(np.sum(tf_tot)) + 1e-12
    # Pure mono / near-identical channels represent a single center guitar
    if float(np.sum(diff_pow)) / total_band_pow < 0.02:
        return 1.0, 1.0

    # Mask out dead-center phase-locked bins (e.g., center-panned lead solo or bleed)
    # so shared center melodies don't artificially inflate L/R side similarity.
    non_center_mask = (diff_pow >= 0.15 * tf_tot).astype(np.float32)
    mag_l = (np.abs(z_l_band) * non_center_mask).astype(np.float32)
    mag_r = (np.abs(z_r_band) * non_center_mask).astype(np.float32)
    pow_l = np.square(mag_l)
    pow_r = np.square(mag_r)
    band_freqs = freqs[band_mask]

    pitch_classes = np.mod(
        np.rint(69.0 + 12.0 * np.log2(np.maximum(band_freqs, 1.0) / 440.0)).astype(
            np.int32
        ),
        12,
    )

    n_frames = pow_l.shape[1]
    chroma_l = np.zeros((12, n_frames), dtype=np.float32)
    chroma_r = np.zeros((12, n_frames), dtype=np.float32)
    for pc in range(12):
        pc_mask = pitch_classes == pc
        if np.any(pc_mask):
            chroma_l[pc] = np.sum(pow_l[pc_mask], axis=0)
            chroma_r[pc] = np.sum(pow_r[pc_mask], axis=0)

    chroma_l_smooth = _moving_average_time(chroma_l, width=3)
    chroma_r_smooth = _moving_average_time(chroma_r, width=3)

    e_l = np.sum(pow_l, axis=0)
    e_r = np.sum(pow_r, axis=0)
    e_tot = e_l + e_r
    max_e = float(np.max(e_tot)) if e_tot.size else 0.0
    if max_e <= 1e-12:
        return 0.0, 0.0

    active = e_tot > (0.01 * max_e)
    lr_chroma_corr = 0.0
    if np.any(active):
        cl_act = chroma_l_smooth[:, active]
        cr_act = chroma_r_smooth[:, active]
        dots = np.sum(cl_act * cr_act, axis=0)
        norms = np.linalg.norm(cl_act, axis=0) * np.linalg.norm(cr_act, axis=0) + 1e-12
        cos_sim = np.clip(dots / norms, 0.0, 1.0)
        w = e_tot[active]
        lr_chroma_corr = float(np.sum(cos_sim * w) / (float(np.sum(w)) + 1e-12))

    # Half-wave rectified spectral flux onset agreement (supports +-45ms micro-timing offset)
    frame_mag_l = np.sum(mag_l, axis=0)
    frame_mag_r = np.sum(mag_r, axis=0)
    ref_l = float(np.percentile(frame_mag_l, 90)) if frame_mag_l.size else 0.0
    ref_r = float(np.percentile(frame_mag_r, 90)) if frame_mag_r.size else 0.0
    flux_l = np.sum(np.maximum(0.0, np.diff(mag_l, axis=1, prepend=mag_l[:, :1])), axis=0)
    flux_r = np.sum(np.maximum(0.0, np.diff(mag_r, axis=1, prepend=mag_r[:, :1])), axis=0)
    onsets_l = _pick_onset_peaks(flux_l, frame_sec=frame_sec, ref_energy=ref_l)
    onsets_r = _pick_onset_peaks(flux_r, frame_sec=frame_sec, ref_energy=ref_r)

    lr_onset_agreement = 0.0
    if len(onsets_l) >= 3 and len(onsets_r) >= 3:
        tol_s = 0.045
        match_l = sum(1 for tl in onsets_l if any(abs(tl - tr) <= tol_s for tr in onsets_r))
        match_r = sum(1 for tr in onsets_r if any(abs(tr - tl) <= tol_s for tl in onsets_l))
        lr_onset_agreement = float((match_l + match_r) / (len(onsets_l) + len(onsets_r)))

    return round(lr_chroma_corr, 4), round(lr_onset_agreement, 4)


def _analyze_guitar_details(
    stereo: np.ndarray,
    sr: int,
) -> tuple[float, float, bool, float, float, float, float]:
    """Return (side_mid_ratio, pan_std, has_dual_sides, polyphony_ratio, center_solo_ratio, lr_chroma_corr, lr_onset_agreement)."""
    if stereo.shape[0] < 2 or stereo.shape[1] < 2048:
        return 0.0, 0.0, False, 0.0, 0.0, 0.0, 0.0

    max_samples = int(45.0 * sr)
    left = stereo[0, :max_samples]
    right = stereo[1, :max_samples]
    lr_chroma_corr, lr_onset_agreement = compute_lr_guitar_similarity(left, right, sr)

    mid = 0.5 * (left + right)
    side = 0.5 * (left - right)
    mid_rms = float(np.sqrt(np.mean(np.square(mid, dtype=np.float32))))
    side_rms = float(np.sqrt(np.mean(np.square(side, dtype=np.float32))))
    side_mid_ratio = side_rms / (mid_rms + 1e-8)

    freqs, _t, z_l = stft(left, fs=sr, nperseg=1024, noverlap=768)
    _f2, _t2, z_r = stft(right, fs=sr, nperseg=1024, noverlap=768)

    mag_l2 = np.abs(z_l) ** 2
    mag_r2 = np.abs(z_r) ** 2
    tf_tot = mag_l2 + mag_r2

    active_tf = tf_tot > (float(np.max(tf_tot)) * 1e-4 + 1e-12)
    if not np.any(active_tf):
        return (
            round(side_mid_ratio, 4),
            0.0,
            False,
            0.0,
            0.0,
            lr_chroma_corr,
            lr_onset_agreement,
        )

    tf_pan = (mag_r2[active_tf] - mag_l2[active_tf]) / (tf_tot[active_tf] + 1e-12)
    weights = tf_tot[active_tf]
    weights = weights / (float(np.sum(weights)) + 1e-12)
    pan_mean = float(np.sum(tf_pan * weights))
    pan_var = float(np.sum(weights * ((tf_pan - pan_mean) ** 2)))
    pan_std = float(np.sqrt(max(0.0, pan_var)))

    left_share = float(np.sum(weights[tf_pan <= -0.15]))
    right_share = float(np.sum(weights[tf_pan >= 0.15]))
    has_dual_sides = left_share >= 0.12 and right_share >= 0.12

    frame_tot = np.sum(tf_tot, axis=0)
    active_frames = frame_tot > (float(np.max(frame_tot)) * 1e-3 + 1e-12)
    if not np.any(active_frames):
        return (
            round(side_mid_ratio, 4),
            round(pan_std, 4),
            has_dual_sides,
            0.0,
            0.0,
            lr_chroma_corr,
            lr_onset_agreement,
        )

    low_mask = (freqs >= 80.0) & (freqs <= 320.0)
    high_mask = (freqs >= 420.0) & (freqs <= 2400.0)
    band_mask = (freqs >= 75.0) & (freqs <= 4500.0)

    e_band = np.sum(tf_tot[band_mask][:, active_frames], axis=0) + 1e-12
    low_share = np.sum(tf_tot[low_mask][:, active_frames], axis=0) / e_band
    high_share = np.sum(tf_tot[high_mask][:, active_frames], axis=0) / e_band
    polyphony_ratio = float(np.mean((low_share >= 0.18) & (high_share >= 0.18)))

    center_pow = np.clip(2.0 * np.real(z_l * np.conj(z_r)), 0.0, tf_tot)
    center_dom = np.sum(center_pow[:, active_frames], axis=0) / (
        frame_tot[active_frames] + 1e-12
    )
    center_high = np.sum(center_pow[high_mask][:, active_frames], axis=0) / (
        np.sum(center_pow[band_mask][:, active_frames], axis=0) + 1e-12
    )
    center_solo_ratio = float(np.mean((center_dom >= 0.35) & (center_high >= 0.45)))

    return (
        round(side_mid_ratio, 4),
        round(pan_std, 4),
        has_dual_sides,
        round(polyphony_ratio, 4),
        round(center_solo_ratio, 4),
        lr_chroma_corr,
        lr_onset_agreement,
    )


_BASE_THRESHOLDS: dict[StemName, tuple[float, float]] = {
    "vocals": (-22.0, 0.04),
    "guitar": (-20.0, 0.04),
    "piano": (-19.0, 0.05),
    "bass": (-22.0, 0.04),
    "drums": (-24.0, 0.04),
    "other": (-22.0, 0.04),
}


def analyze_instrument_presence(
    stem_paths: Mapping[str, Path],
    ffmpeg_bin: str = "ffmpeg",
) -> InstrumentPresenceReport:
    """Detect stem presence (with vocal/piano bleed suppression) and guitar count (0/1/2)."""
    loaded: dict[StemName, tuple[np.ndarray, int, np.ndarray, float]] = {}
    rms_sq_sum = 0.0

    for stem in STEM_NAMES:
        p = stem_paths.get(stem)
        if p is None or not p.exists():
            continue
        stereo, sr = _load_decimated_stereo(p, ffmpeg_bin=ffmpeg_bin)
        mono = 0.5 * (stereo[0] + stereo[1]) if stereo.shape[0] >= 2 else stereo[0]
        rms = float(np.sqrt(np.mean(np.square(mono, dtype=np.float32)))) if mono.size else 0.0
        rms_sq_sum += rms * rms
        loaded[stem] = (stereo, sr, mono, rms)

    mix_rms = max(math.sqrt(rms_sq_sum), 1e-7)

    stems_info: dict[StemName, StemPresenceInfo] = {}
    skipped_midi: list[StemName] = []

    guitar_pan_std = 0.0
    guitar_side_mid = 0.0
    guitar_poly_ratio = 0.0
    guitar_dual_sides = False
    guitar_center_solo = 0.0
    guitar_lr_chroma_corr = 0.0
    guitar_lr_onset_agreement = 0.0

    for stem in STEM_NAMES:
        if stem not in loaded:
            stems_info[stem] = StemPresenceInfo(
                present=False,
                relative_db=-80.0,
                active_ratio=0.0,
                reason="missing_stem",
            )
            skipped_midi.append(stem)
            continue

        stereo, sr, mono, rms = loaded[stem]
        rel_db = round(20.0 * math.log10((rms + 1e-8) / mix_rms), 2)
        active_ratio, active_frames = _compute_active_ratio(mono, sr, mix_rms)
        active_ratio_r = round(active_ratio, 4)

        min_db, min_active = _BASE_THRESHOLDS[stem]
        if rel_db < min_db or active_ratio < min_active:
            stems_info[stem] = StemPresenceInfo(
                present=False,
                relative_db=rel_db,
                active_ratio=active_ratio_r,
                reason="below_level_threshold",
            )
            skipped_midi.append(stem)
            continue

        present = True
        reason = "detected"

        if stem == "vocals":
            voice_ratio, high_bleed, flatness, _ = _analyze_spectral_bleed(
                mono, sr, active_frames
            )
            if (
                voice_ratio < 0.34
                or flatness > 0.36
                or high_bleed > 0.52
                or (rel_db < -15.0 and (voice_ratio < 0.44 or flatness > 0.28))
            ):
                present = False
                reason = "bleed_filtered"
        elif stem == "piano":
            _, _, flatness, piano_mid_ratio = _analyze_spectral_bleed(
                mono, sr, active_frames
            )
            if piano_mid_ratio < 0.30 and rel_db < -12.0:
                present = False
                reason = "bleed_filtered"
            elif flatness > 0.45 and rel_db < -14.0:
                present = False
                reason = "bleed_filtered"

        stems_info[stem] = StemPresenceInfo(
            present=present,
            relative_db=rel_db,
            active_ratio=active_ratio_r,
            reason=reason,
        )
        if not present:
            skipped_midi.append(stem)
        elif stem == "guitar":
            (
                guitar_side_mid,
                guitar_pan_std,
                guitar_dual_sides,
                guitar_poly_ratio,
                guitar_center_solo,
                guitar_lr_chroma_corr,
                guitar_lr_onset_agreement,
            ) = _analyze_guitar_details(stereo, sr)

    guitar_present = stems_info["guitar"].present
    is_double_tracked = (
        guitar_lr_chroma_corr >= 0.72 or guitar_lr_onset_agreement >= 0.70
    )
    if not guitar_present:
        guitar_count = 0
    elif is_double_tracked:
        guitar_count = 1
    elif (
        (guitar_side_mid >= 0.18 and guitar_pan_std >= 0.18 and guitar_dual_sides)
        or (
            guitar_side_mid >= 0.14
            and guitar_pan_std >= 0.14
            and guitar_poly_ratio >= 0.45
        )
        or (guitar_side_mid >= 0.12 and guitar_center_solo >= 0.12)
    ):
        guitar_count = 2
    else:
        guitar_count = 1

    return InstrumentPresenceReport(
        stems=stems_info,
        guitar_count=guitar_count,  # type: ignore[arg-type]
        guitar_stereo_pan_std=guitar_pan_std,
        guitar_side_mid_ratio=guitar_side_mid,
        guitar_polyphony_ratio=guitar_poly_ratio,
        guitar_lr_chroma_corr=guitar_lr_chroma_corr,
        guitar_lr_onset_agreement=guitar_lr_onset_agreement,
        skipped_midi_stems=skipped_midi,
    )
