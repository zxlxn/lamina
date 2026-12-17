from __future__ import annotations

import math

import numpy as np
from scipy.signal import butter, sosfiltfilt, stft

from app.schemas import GuitarTone
from app.services.midi.types import NoteEvent


def classify_guitar_tone(y: np.ndarray, sr: int) -> GuitarTone:
    """Classify guitar stem audio as 'distorted_electric' vs 'clean_acoustic'."""
    arr = np.asarray(y, dtype=np.float32)
    if arr.ndim > 1:
        arr = np.mean(arr, axis=0)
    if arr.size < 1024 or sr <= 0:
        return "clean_acoustic"

    abs_arr = np.abs(arr)
    peak = float(np.max(abs_arr))
    if peak < 1e-4:
        return "clean_acoustic"

    # Trim to active samples
    active = arr[abs_arr >= peak * 0.04]
    if active.size < 1024:
        active = arr

    max_eval = min(active.size, int(30.0 * sr))
    sample = active[:max_eval]

    rms = float(np.sqrt(np.mean(np.square(sample, dtype=np.float32)))) + 1e-8
    p99 = float(np.percentile(np.abs(sample), 99.0))
    crest_factor = p99 / rms

    nperseg = min(1024, sample.size)
    freqs, _t, z = stft(sample, fs=sr, nperseg=nperseg, noverlap=nperseg // 2)
    power = np.mean(np.abs(z) ** 2, axis=1)
    eps = 1e-12

    full_mask = (freqs >= 75.0) & (freqs <= min(5500.0, sr * 0.48))
    high_mask = (freqs >= 2200.0) & (freqs <= min(5500.0, sr * 0.48))
    flat_mask = (freqs >= 300.0) & (freqs <= min(5500.0, sr * 0.48))

    full_e = float(np.sum(power[full_mask])) + eps
    high_e = float(np.sum(power[high_mask]))
    high_ratio = high_e / full_e

    flat_mag = np.sqrt(power[flat_mask] + eps)
    if flat_mag.size > 4:
        spectral_flatness = float(
            math.exp(float(np.mean(np.log(flat_mag)))) / (float(np.mean(flat_mag)) + eps)
        )
    else:
        spectral_flatness = 0.0

    if high_ratio >= 0.22:
        return "distorted_electric"

    votes = 0
    if high_ratio >= 0.13:
        votes += 1
    if spectral_flatness >= 0.15:
        votes += 1
    if crest_factor <= 5.2:
        votes += 1

    return "distorted_electric" if votes >= 2 else "clean_acoustic"


def suppress_guitar_overtone_ghosts(
    notes: list[NoteEvent],
    tone: GuitarTone = "distorted_electric",
    onset_window_ms: float = 20.0,
) -> tuple[list[NoteEvent], int]:
    """Remove +12/+19/+24 harmonic ghost notes inside the attack window while preserving +7 5ths and loud octaves."""
    if len(notes) < 2:
        return list(notes), 0

    window_s = max(0.005, onset_window_ms / 1000.0)
    vel_cap = 0.92 if tone == "distorted_electric" else 0.62
    ordered = sorted(notes, key=lambda n: (n.start, n.pitch))

    suppressed: set[int] = set()
    for i, cand in enumerate(ordered):
        for j, root in enumerate(ordered):
            if i == j or j in suppressed:
                continue
            if root.pitch >= cand.pitch:
                continue
            if abs(cand.start - root.start) > window_s:
                continue
            if root.end <= cand.start:
                continue

            interval = cand.pitch - root.pitch
            # Strictly only suppress octave (+12), octave+5th (+19), double octave (+24); keep +7 power-chord 5ths
            if interval in (12, 19, 24) and cand.velocity < root.velocity * vel_cap:
                suppressed.add(i)
                break

    kept = [n for idx, n in enumerate(ordered) if idx not in suppressed]
    return kept, len(suppressed)


def preprocess_guitar_audio(
    y: np.ndarray,
    sr: int,
    low_hz: float = 75.0,
    high_hz: float = 5500.0,
    order: int = 8,
) -> np.ndarray:
    """Zero-phase 75Hz-5.5kHz bandpass filter preserving Drop D/Eb lows and solo harmonics."""
    arr = np.asarray(y, dtype=np.float32)
    if arr.size <= 32 or sr <= 0:
        return arr

    nyquist = sr * 0.5
    low = max(10.0, min(low_hz, nyquist * 0.8))
    high = min(high_hz, nyquist * 0.92)
    if high <= low + 10.0:
        return arr

    sos = butter(order, [low, high], btype="bandpass", fs=sr, output="sos")
    filtered = sosfiltfilt(sos, arr.astype(np.float64, copy=False))
    return filtered.astype(np.float32, copy=False)


def merge_sustain_notes(
    notes: list[NoteEvent],
    max_gap_ms: float = 40.0,
) -> list[NoteEvent]:
    """Merge fragmented same-pitch sustain notes separated by <= max_gap_ms."""
    if not notes or max_gap_ms <= 0.0:
        return sorted(notes, key=lambda n: (n.start, n.pitch))

    max_gap_s = max_gap_ms / 1000.0
    by_pitch: dict[int, list[NoteEvent]] = {}
    for note in notes:
        by_pitch.setdefault(note.pitch, []).append(note)

    merged_all: list[NoteEvent] = []
    for pitch, pitch_notes in by_pitch.items():
        ordered = sorted(pitch_notes, key=lambda n: (n.start, n.end))
        current = NoteEvent(
            pitch=pitch,
            start=ordered[0].start,
            end=ordered[0].end,
            velocity=ordered[0].velocity,
            pan_score=ordered[0].pan_score,
        )
        cur_dur = max(1e-4, current.end - current.start)

        for nxt in ordered[1:]:
            gap = nxt.start - current.end
            if gap <= max_gap_s:
                nxt_dur = max(1e-4, nxt.end - nxt.start)
                total_dur = cur_dur + nxt_dur
                current.pan_score = round(
                    (current.pan_score * cur_dur + nxt.pan_score * nxt_dur) / total_dur,
                    4,
                )
                current.end = max(current.end, nxt.end)
                current.velocity = max(current.velocity, nxt.velocity)
                cur_dur = max(1e-4, current.end - current.start)
            else:
                merged_all.append(current)
                current = NoteEvent(
                    pitch=pitch,
                    start=nxt.start,
                    end=nxt.end,
                    velocity=nxt.velocity,
                    pan_score=nxt.pan_score,
                )
                cur_dur = max(1e-4, current.end - current.start)

        merged_all.append(current)

    return sorted(merged_all, key=lambda n: (n.start, n.pitch))
