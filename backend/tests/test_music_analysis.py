from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from app.services.music_analysis import analyze_bpm_and_key


def _write_synthetic_a_minor_120bpm_wav(path: Path) -> None:
    sr = 22050
    duration = 4.0
    t = np.linspace(0.0, duration, int(sr * duration), endpoint=False)

    # A minor triad: A3 (220 Hz), C4 (261.63 Hz), E4 (329.63 Hz)
    chord = (
        0.25 * np.sin(2.0 * np.pi * 220.0 * t)
        + 0.22 * np.sin(2.0 * np.pi * 261.63 * t)
        + 0.22 * np.sin(2.0 * np.pi * 329.63 * t)
    )

    # 120 BPM pulse (every 0.5s)
    beat_env = np.zeros_like(t)
    for beat_sec in np.arange(0.0, duration, 0.5):
        idx = int(beat_sec * sr)
        width = int(0.05 * sr)
        end = min(len(t), idx + width)
        beat_env[idx:end] = np.exp(-np.linspace(0.0, 5.0, end - idx))

    signal = chord * (0.4 + 0.6 * beat_env)
    pcm = np.clip(signal * 32767.0, -32768, 32767).astype(np.int16)

    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def test_analyze_bpm_and_key_synthetic(tmp_path: Path) -> None:
    wav_path = tmp_path / "a_minor_120.wav"
    _write_synthetic_a_minor_120bpm_wav(wav_path)

    result = analyze_bpm_and_key(wav_path)
    assert isinstance(result.bpm, float)
    assert result.bpm > 0.0
    assert result.key_tonic in {"A", "C"}
    assert result.key_mode in {"minor", "major"}
    assert result.key_label.endswith(("major", "minor"))
    assert 0.0 <= result.key_confidence <= 1.0
