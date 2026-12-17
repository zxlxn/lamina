from __future__ import annotations

import numpy as np
from scipy.signal import butter, sosfiltfilt

from app.services.midi.types import NoteEvent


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
