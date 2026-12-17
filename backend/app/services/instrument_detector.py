from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import librosa
import numpy as np
import soundfile as sf
from scipy.signal import stft

from app.schemas import (
    GuitarMixArchetype,
    InstrumentPresenceReport,
    STEM_NAMES,
    StemName,
    StemPresenceInfo,
)
from app.services.separation.base import decode_audio_stereo_f32


@dataclass(slots=True)
class GuitarMixAnalysis:
    archetype: GuitarMixArchetype
    lr_fullpitch_corr: float
    lr_centroid_diff_hz: float
    mid_lead_excess: float
    lr_onset_agreement: float
    side_mid_ratio: float
    pan_std: float
    has_dual_sides: bool
    polyphony_ratio: float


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


def _compute_active_ratio(
    mono: np.ndarray,
    sr: int,
    mix_rms: float,
    stem: StemName | None = None,
) -> tuple[float, np.ndarray]:
    frame_len = max(256, int(0.5 * sr))
    if mono.size == 0:
        return 0.0, np.zeros(0, dtype=bool)
    n_frames = max(1, mono.size // frame_len)
    trimmed = mono[: n_frames * frame_len].reshape(n_frames, frame_len)
    frame_rms = np.sqrt(np.mean(np.square(trimmed, dtype=np.float32), axis=1))
    if stem in ("vocals", "piano"):
        # Conservative -42 dBFS floor preserves rock/reverb/husky vocals and soft keys
        thresh = 10.0 ** (-42.0 / 20.0)
    else:
        thresh = max(0.004, 0.08 * mix_rms)
    active = frame_rms > thresh
    return float(np.mean(active)), active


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


def _compute_fullpitch_cqt_power(sig: np.ndarray, sr: int) -> np.ndarray:
    """Compute 60-bin (C2..B6) full-pitch CQT power matrix (60, frames)."""
    y = np.ascontiguousarray(sig, dtype=np.float32)
    work_sr = sr
    if work_sr > 30000:
        y = np.ascontiguousarray(y[::2], dtype=np.float32)
        work_sr = work_sr // 2
    min_len = 4096
    if y.size < min_len:
        y = np.pad(y, (0, min_len - y.size))
    cqt = librosa.cqt(
        y=y,
        sr=work_sr,
        hop_length=512,
        fmin=float(librosa.note_to_hz("C2")),
        n_bins=60,
        bins_per_octave=12,
    )
    return np.square(np.abs(cqt)).astype(np.float32)


def classify_guitar_mix_archetype(
    left: np.ndarray,
    right: np.ndarray,
    sr: int,
) -> GuitarMixAnalysis:
    """Layer-1 classifier distinguishing unified, panned_twin, and wide_rhythm_center_lead."""
    n_samples = min(left.size, right.size)
    if n_samples < 2048 or sr <= 0:
        return GuitarMixAnalysis("unified", 1.0, 0.0, 0.0, 1.0, 0.0, 0.0, False, 0.0)

    max_samples = min(n_samples, int(45.0 * sr))
    l_seg = np.ascontiguousarray(left[:max_samples], dtype=np.float32)
    r_seg = np.ascontiguousarray(right[:max_samples], dtype=np.float32)

    mid = 0.5 * (l_seg + r_seg)
    side = 0.5 * (l_seg - r_seg)
    mid_rms = float(np.sqrt(np.mean(np.square(mid, dtype=np.float32))))
    side_rms = float(np.sqrt(np.mean(np.square(side, dtype=np.float32))))
    side_mid_ratio = side_rms / (mid_rms + 1e-8)

    nperseg = 4096 if sr >= 32000 else 2048
    noverlap = (nperseg * 3) // 4
    hop = nperseg - noverlap
    frame_sec = hop / float(sr)

    freqs, _t, z_l = stft(l_seg, fs=sr, nperseg=nperseg, noverlap=noverlap)
    _f2, _t2, z_r = stft(r_seg, fs=sr, nperseg=nperseg, noverlap=noverlap)

    eps = 1e-12
    mag_l2 = (np.abs(z_l) ** 2).astype(np.float32)
    mag_r2 = (np.abs(z_r) ** 2).astype(np.float32)
    tf_tot = mag_l2 + mag_r2

    band_mask = (freqs >= 65.0) & (freqs <= 4500.0)
    if not np.any(band_mask):
        return GuitarMixAnalysis("unified", 1.0, 0.0, 0.0, 1.0, round(side_mid_ratio, 4), 0.0, False, 0.0)

    diff_pow = (np.abs(z_l[band_mask] - z_r[band_mask]) ** 2).astype(np.float32)
    tf_band = tf_tot[band_mask]
    total_band_pow = float(np.sum(tf_band)) + eps
    if float(np.sum(diff_pow)) / total_band_pow < 0.02:
        return GuitarMixAnalysis(
            "unified",
            1.0,
            0.0,
            0.0,
            1.0,
            round(side_mid_ratio, 4),
            0.0,
            False,
            0.0,
        )

    # Panning std & dual-side shares
    active_tf = tf_tot > (float(np.max(tf_tot)) * 1e-4 + eps)
    pan_std = 0.0
    has_dual_sides = False
    if np.any(active_tf):
        tf_pan = (mag_r2[active_tf] - mag_l2[active_tf]) / (tf_tot[active_tf] + eps)
        w = tf_tot[active_tf]
        w = w / (float(np.sum(w)) + eps)
        pan_mean = float(np.sum(tf_pan * w))
        pan_var = float(np.sum(w * ((tf_pan - pan_mean) ** 2)))
        pan_std = float(np.sqrt(max(0.0, pan_var)))
        left_share = float(np.sum(w[tf_pan <= -0.15]))
        right_share = float(np.sum(w[tf_pan >= 0.15]))
        has_dual_sides = left_share >= 0.12 and right_share >= 0.12

    # Frame-level polyphony ratio
    frame_tot = np.sum(tf_tot, axis=0)
    active_frames = frame_tot > (float(np.max(frame_tot)) * 1e-3 + eps)
    polyphony_ratio = 0.0
    if np.any(active_frames):
        low_mask = (freqs >= 80.0) & (freqs <= 320.0)
        high_mask = (freqs >= 420.0) & (freqs <= 2400.0)
        e_band = np.sum(tf_band[:, active_frames], axis=0) + eps
        low_share = np.sum(tf_tot[low_mask][:, active_frames], axis=0) / e_band
        high_share = np.sum(tf_tot[high_mask][:, active_frames], axis=0) / e_band
        polyphony_ratio = float(np.mean((low_share >= 0.18) & (high_share >= 0.18)))

    # L/R spectral centroid diff (Hz) on non-dead-center bins
    non_center_band = (diff_pow >= 0.15 * tf_band).astype(np.float32)
    l_spec = np.sum(mag_l2[band_mask] * non_center_band, axis=1)
    r_spec = np.sum(mag_r2[band_mask] * non_center_band, axis=1)
    band_freqs = freqs[band_mask]
    if float(np.sum(l_spec)) > eps and float(np.sum(r_spec)) > eps:
        cent_l = float(np.sum(band_freqs * l_spec) / (float(np.sum(l_spec)) + eps))
        cent_r = float(np.sum(band_freqs * r_spec) / (float(np.sum(r_spec)) + eps))
        lr_centroid_diff_hz = abs(cent_l - cent_r)
    else:
        lr_centroid_diff_hz = 0.0

    # 60-bin Full-Pitch CQT (C2..B6) correlation across L/R
    cqt_l = _moving_average_time(_compute_fullpitch_cqt_power(l_seg, sr), width=3)
    cqt_r = _moving_average_time(_compute_fullpitch_cqt_power(r_seg, sr), width=3)
    n_cqt_frames = min(cqt_l.shape[1], cqt_r.shape[1])
    cqt_l = cqt_l[:, :n_cqt_frames]
    cqt_r = cqt_r[:, :n_cqt_frames]
    e_cqt = np.sum(cqt_l, axis=0) + np.sum(cqt_r, axis=0)
    max_cqt = float(np.max(e_cqt)) if e_cqt.size else 0.0
    lr_fullpitch_corr = 0.0
    if max_cqt > eps:
        act_cqt = e_cqt > (0.01 * max_cqt)
        if np.any(act_cqt):
            cl_a = cqt_l[:, act_cqt]
            cr_a = cqt_r[:, act_cqt]
            dots = np.sum(cl_a * cr_a, axis=0)
            norms = np.linalg.norm(cl_a, axis=0) * np.linalg.norm(cr_a, axis=0) + eps
            cos_sim = np.clip(dots / norms, 0.0, 1.0)
            w_cqt = e_cqt[act_cqt]
            lr_fullpitch_corr = float(np.sum(cos_sim * w_cqt) / (float(np.sum(w_cqt)) + eps))

    # Onset agreement
    mag_l = (np.abs(z_l[band_mask]) * non_center_band).astype(np.float32)
    mag_r = (np.abs(z_r[band_mask]) * non_center_band).astype(np.float32)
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

    # Mid/Side 400Hz..4kHz independent excess for Type C detection
    mid_lead_excess = 0.0
    if side_mid_ratio >= 0.14 and np.any(active_frames):
        z_mid = 0.5 * (z_l + z_r)
        z_side = 0.5 * (z_l - z_r)
        mid_pow = (np.abs(z_mid) ** 2).astype(np.float32)
        side_pow = (np.abs(z_side) ** 2).astype(np.float32)

        high_mid_mask = (freqs >= 400.0) & (freqs <= 4000.0)
        low_rhy_mask = (freqs >= 75.0) & (freqs < 400.0)

        e_high_mid = np.sum(mid_pow[high_mid_mask], axis=0)
        e_high_side = np.sum(side_pow[high_mid_mask], axis=0)
        sm_high_mid = _moving_average_time(e_high_mid[None, :], width=5)[0]
        sm_high_side = _moving_average_time(e_high_side[None, :], width=5)[0]
        sm_high_tot = sm_high_mid + sm_high_side

        e_low_mid_sum = float(np.sum(mid_pow[low_rhy_mask][:, active_frames]))
        e_low_side_sum = float(np.sum(side_pow[low_rhy_mask][:, active_frames]))
        total_act_pow = float(np.sum(frame_tot[active_frames])) + eps
        if (e_low_mid_sum + e_low_side_sum) >= 0.02 * total_act_pow:
            low_excess = max(
                0.0,
                (e_low_mid_sum - e_low_side_sum) / (e_low_mid_sum + e_low_side_sum + eps),
            )
        else:
            low_excess = 0.0

        max_htot = float(np.max(sm_high_tot)) if sm_high_tot.size else 0.0
        high_active = active_frames & (sm_high_tot > 0.01 * max_htot)
        if np.any(high_active):
            raw_high_excess = (sm_high_mid - sm_high_side) / (sm_high_tot + eps)
            frame_excess = np.maximum(0.0, raw_high_excess - 0.85 * low_excess)
            pct85 = float(np.percentile(frame_excess[high_active], 85))
            solo_frac = float(np.mean(frame_excess[high_active] >= 0.25))
            if solo_frac >= 0.06:
                mid_lead_excess = pct85
            else:
                mid_lead_excess = float(np.mean(frame_excess[high_active]))

    # Classify mix archetype
    archetype: GuitarMixArchetype = "unified"
    has_stereo_width = side_mid_ratio >= 0.12 and (
        pan_std >= 0.12 or has_dual_sides or lr_centroid_diff_hz >= 220.0
    )
    if (lr_fullpitch_corr < 0.78 or lr_centroid_diff_hz >= 220.0) and has_stereo_width:
        archetype = "panned_twin"
    elif lr_fullpitch_corr >= 0.78 and mid_lead_excess >= 0.25 and side_mid_ratio >= 0.14:
        archetype = "wide_rhythm_center_lead"

    return GuitarMixAnalysis(
        archetype=archetype,
        lr_fullpitch_corr=round(lr_fullpitch_corr, 4),
        lr_centroid_diff_hz=round(lr_centroid_diff_hz, 2),
        mid_lead_excess=round(mid_lead_excess, 4),
        lr_onset_agreement=round(lr_onset_agreement, 4),
        side_mid_ratio=round(side_mid_ratio, 4),
        pan_std=round(pan_std, 4),
        has_dual_sides=has_dual_sides,
        polyphony_ratio=round(polyphony_ratio, 4),
    )


def compute_lr_guitar_similarity(
    left: np.ndarray,
    right: np.ndarray,
    sr: int,
) -> tuple[float, float]:
    """Return (lr_fullpitch_corr, lr_onset_agreement) via 60-bin full-pitch CQT + onset peaks."""
    res = classify_guitar_mix_archetype(left, right, sr)
    return res.lr_fullpitch_corr, res.lr_onset_agreement


_BASE_THRESHOLDS: dict[StemName, tuple[float, float]] = {
    "vocals": (-28.0, 0.03),
    "guitar": (-20.0, 0.04),
    "piano": (-30.0, 0.025),
    "bass": (-22.0, 0.04),
    "drums": (-24.0, 0.04),
    "other": (-22.0, 0.04),
}


def analyze_instrument_presence(
    stem_paths: Mapping[str, Path],
    ffmpeg_bin: str = "ffmpeg",
) -> InstrumentPresenceReport:
    """Detect stem presence (conservative thresholds) and Layer-1 guitar mix archetype."""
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

    guitar_mix = GuitarMixAnalysis("unified", 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, False, 0.0)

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
        active_ratio, _active_frames = _compute_active_ratio(mono, sr, mix_rms, stem=stem)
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

        stems_info[stem] = StemPresenceInfo(
            present=True,
            relative_db=rel_db,
            active_ratio=active_ratio_r,
            reason="detected",
        )
        if stem == "guitar" and stereo.shape[0] >= 2:
            guitar_mix = classify_guitar_mix_archetype(stereo[0], stereo[1], sr)

    guitar_present = stems_info["guitar"].present
    if not guitar_present:
        guitar_count = 0
    elif guitar_mix.archetype in ("panned_twin", "wide_rhythm_center_lead"):
        guitar_count = 2
    else:
        guitar_count = 1

    return InstrumentPresenceReport(
        stems=stems_info,
        guitar_count=guitar_count,  # type: ignore[arg-type]
        guitar_mix_archetype=guitar_mix.archetype if guitar_present else "unified",
        guitar_stereo_pan_std=guitar_mix.pan_std,
        guitar_side_mid_ratio=guitar_mix.side_mid_ratio,
        guitar_polyphony_ratio=guitar_mix.polyphony_ratio,
        guitar_lr_chroma_corr=guitar_mix.lr_fullpitch_corr,
        guitar_lr_fullpitch_corr=guitar_mix.lr_fullpitch_corr,
        guitar_lr_centroid_diff_hz=guitar_mix.lr_centroid_diff_hz,
        guitar_mid_lead_excess=guitar_mix.mid_lead_excess,
        guitar_lr_onset_agreement=guitar_mix.lr_onset_agreement,
        skipped_midi_stems=skipped_midi,
    )
