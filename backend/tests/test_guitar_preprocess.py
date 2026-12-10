from __future__ import annotations

import numpy as np
import pytest

from app.services.midi.guitar_preprocess import (
    merge_sustain_notes,
    preprocess_guitar_audio,
)
from app.services.midi.types import NoteEvent


def _band_rms(signal: np.ndarray, sr: int, target_hz: float, bw_hz: float = 20.0) -> float:
    freqs = np.fft.rfftfreq(len(signal), d=1.0 / sr)
    spec = np.abs(np.fft.rfft(signal))
    mask = (freqs >= target_hz - bw_hz) & (freqs <= target_hz + bw_hz)
    return float(np.sqrt(np.mean(spec[mask] ** 2)))


def test_preprocess_guitar_audio_bandpass_80_to_3500hz() -> None:
    sr = 16000
    duration = 1.0
    t = np.linspace(0.0, duration, int(sr * duration), endpoint=False)

    low_rumble = 0.6 * np.sin(2.0 * np.pi * 50.0 * t)
    mid_guitar = 0.6 * np.sin(2.0 * np.pi * 440.0 * t)
    high_fizz = 0.6 * np.sin(2.0 * np.pi * 6500.0 * t)
    composite = (low_rumble + mid_guitar + high_fizz).astype(np.float32)

    filtered = preprocess_guitar_audio(composite, sr=sr)
    assert filtered.dtype == np.float32
    assert len(filtered) == len(composite)

    orig_50 = _band_rms(composite, sr, 50.0)
    orig_440 = _band_rms(composite, sr, 440.0)
    orig_6500 = _band_rms(composite, sr, 6500.0)

    filt_50 = _band_rms(filtered, sr, 50.0)
    filt_440 = _band_rms(filtered, sr, 440.0)
    filt_6500 = _band_rms(filtered, sr, 6500.0)

    assert filt_440 > 0.70 * orig_440
    assert filt_50 < 0.25 * orig_50
    assert filt_6500 < 0.10 * orig_6500


def test_merge_sustain_notes_40ms_gap() -> None:
    notes = [
        NoteEvent(pitch=64, start=0.0, end=0.20, velocity=82, pan_score=-0.2),
        NoteEvent(pitch=64, start=0.225, end=0.45, velocity=95, pan_score=0.0),  # 25ms gap -> merge
        NoteEvent(pitch=64, start=0.53, end=0.70, velocity=88, pan_score=0.1),   # 80ms gap -> keep separate
        NoteEvent(pitch=67, start=0.46, end=0.60, velocity=90, pan_score=0.2),   # different pitch -> keep separate
    ]

    merged = merge_sustain_notes(notes, max_gap_ms=40.0)
    p64 = [n for n in merged if n.pitch == 64]
    p67 = [n for n in merged if n.pitch == 67]

    assert len(p64) == 2
    assert p64[0].start == pytest.approx(0.0, abs=1e-6)
    assert p64[0].end == pytest.approx(0.45, abs=1e-6)
    assert p64[0].velocity == 95
    assert p64[1].start == pytest.approx(0.53, abs=1e-6)
    assert len(p67) == 1
