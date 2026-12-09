from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from app.services.midi.drum_transcriber import transcribe_drums


def _write_synthetic_drums_wav(path: Path) -> None:
    sr = 44100
    duration = 2.0
    t = np.linspace(0.0, duration, int(sr * duration), endpoint=False)
    audio = np.zeros_like(t)

    # t=0.2s: Kick (80 Hz burst, 40-140 Hz)
    m_kick = (t >= 0.2) & (t < 0.35)
    dt_k = t[m_kick] - 0.2
    audio[m_kick] += 0.85 * np.sin(2.0 * np.pi * 80.0 * dt_k) * np.exp(-18.0 * dt_k)

    # t=0.8s: Snare (350 Hz body, 180-900 Hz)
    m_snare = (t >= 0.8) & (t < 0.95)
    dt_s = t[m_snare] - 0.8
    audio[m_snare] += 0.75 * np.sin(2.0 * np.pi * 350.0 * dt_s) * np.exp(-22.0 * dt_s)

    # t=1.4s: Hi-Hat (8500 Hz burst, 5kHz+)
    m_hat = (t >= 1.4) & (t < 1.50)
    dt_h = t[m_hat] - 1.4
    audio[m_hat] += 0.70 * np.sin(2.0 * np.pi * 8500.0 * dt_h) * np.exp(-40.0 * dt_h)

    pcm = np.clip(audio * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def test_transcribe_drums_kick_snare_hihat(tmp_path: Path) -> None:
    wav_path = tmp_path / "drums.wav"
    _write_synthetic_drums_wav(wav_path)

    notes = transcribe_drums(wav_path)
    assert len(notes) >= 3

    pitches = {n.pitch for n in notes}
    assert 36 in pitches  # Kick
    assert 38 in pitches  # Snare
    assert pitches & {42, 49}  # Hi-Hat or Cymbal

    for n in notes:
        assert 1 <= n.velocity <= 127
        assert n.end > n.start

    kick_times = [n.start for n in notes if n.pitch == 36]
    snare_times = [n.start for n in notes if n.pitch == 38]
    hat_times = [n.start for n in notes if n.pitch in {42, 49}]
    assert any(abs(ts - 0.2) < 0.1 for ts in kick_times)
    assert any(abs(ts - 0.8) < 0.1 for ts in snare_times)
    assert any(abs(ts - 1.4) < 0.1 for ts in hat_times)
