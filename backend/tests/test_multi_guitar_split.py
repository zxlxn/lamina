from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from app.services.midi.multi_guitar_split import (
    analyze_note_band_stereo_pan,
    analyze_stereo_lcr,
    split_guitar_notes,
)
from app.services.midi.types import NoteEvent


def _write_stereo_pan_test_wav(path: Path) -> None:
    sr = 44100
    duration = 1.5
    t = np.linspace(0.0, duration, int(sr * duration), endpoint=False)
    left = np.zeros_like(t)
    right = np.zeros_like(t)

    # 0.0-0.5s: Left-panned 220Hz
    m1 = (t >= 0.0) & (t < 0.5)
    left[m1] = 0.5 * np.sin(2.0 * np.pi * 220.0 * t[m1])

    # 0.5-1.0s: Center-panned 659Hz lead
    m2 = (t >= 0.5) & (t < 1.0)
    sig2 = 0.5 * np.sin(2.0 * np.pi * 659.25 * t[m2])
    left[m2] = sig2
    right[m2] = sig2

    # 1.0-1.5s: Right-panned 330Hz
    m3 = (t >= 1.0) & (t <= 1.5)
    right[m3] = 0.5 * np.sin(2.0 * np.pi * 330.0 * t[m3])

    stereo = np.stack([left, right], axis=1)
    pcm = np.clip(stereo * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def test_split_low_power_chord_and_high_lead_solo() -> None:
    # Low E power chord (E2=40, B2=47, E3=52) + simultaneous high solo (E5=76, G5=79)
    notes = [
        NoteEvent(pitch=40, start=0.0, end=0.8, velocity=95),
        NoteEvent(pitch=47, start=0.0, end=0.8, velocity=90),
        NoteEvent(pitch=52, start=0.0, end=0.8, velocity=92),
        NoteEvent(pitch=76, start=0.0, end=0.4, velocity=110),
        NoteEvent(pitch=79, start=0.4, end=0.8, velocity=112),
    ]

    lead, rhythm, stats = split_guitar_notes(notes)
    assert {n.pitch for n in lead} == {76, 79}
    assert {n.pitch for n in rhythm} == {40, 47, 52}
    assert stats["collision_clusters"] >= 1


def test_split_unplayable_seven_note_cluster() -> None:
    # 7 simultaneous notes (exceeds 6 guitar strings)
    pitches = [48, 52, 55, 60, 64, 67, 72]
    notes = [
        NoteEvent(pitch=p, start=0.0, end=0.5, velocity=85) for p in pitches
    ]

    lead, rhythm, stats = split_guitar_notes(notes)
    assert len(lead) == 1
    assert lead[0].pitch == 72
    assert len(rhythm) <= 6
    assert stats["collision_clusters"] >= 1


def test_stereo_lcr_panning_analysis(tmp_path: Path) -> None:
    wav_path = tmp_path / "guitar_pan.wav"
    _write_stereo_pan_test_wav(wav_path)

    notes = [
        NoteEvent(pitch=57, start=0.05, end=0.45, velocity=85),  # Left
        NoteEvent(pitch=76, start=0.55, end=0.95, velocity=95),  # Center
        NoteEvent(pitch=64, start=1.05, end=1.45, velocity=85),  # Right
    ]
    enriched, lcr = analyze_stereo_lcr(wav_path, notes)
    assert lcr["left"] > 0.0 and lcr["center"] > 0.0 and lcr["right"] > 0.0
    assert enriched[0].pan_score < -0.5  # Left panned
    assert abs(enriched[1].pan_score) < 0.2  # Center panned
    assert enriched[2].pan_score > 0.5  # Right panned


def _write_dual_guitar_band_stereo_wav(path: Path) -> None:
    sr = 44100
    duration = 1.0
    t = np.linspace(0.0, duration, int(sr * duration), endpoint=False)
    # Left channel: Rhythm guitar power/lower frequencies (B3 246.94Hz + E4 329.63Hz)
    left = 0.4 * np.sin(2.0 * np.pi * 246.94 * t) + 0.4 * np.sin(2.0 * np.pi * 329.63 * t)
    # Right channel: Simultaneous Lead guitar melody (E5 659.25Hz, then G5 783.99Hz)
    right = np.where(
        t < 0.5,
        0.5 * np.sin(2.0 * np.pi * 659.25 * t),
        0.5 * np.sin(2.0 * np.pi * 783.99 * t),
    )
    stereo = np.stack([left, right], axis=1)
    pcm = np.clip(stereo * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def test_priority1_frequency_band_stereo_panning_splits_first_and_second_guitar(
    tmp_path: Path,
) -> None:
    wav_path = tmp_path / "dual_pan.wav"
    _write_dual_guitar_band_stereo_wav(wav_path)

    # All notes overlap in time [0.0..1.0s], distinguished by fundamental frequency L/R energy
    notes = [
        NoteEvent(pitch=59, start=0.05, end=0.95, velocity=90),  # B3 246.9Hz (Left)
        NoteEvent(pitch=64, start=0.05, end=0.95, velocity=92),  # E4 329.6Hz (Left)
        NoteEvent(pitch=76, start=0.05, end=0.45, velocity=105), # E5 659.3Hz (Right)
        NoteEvent(pitch=79, start=0.55, end=0.95, velocity=108), # G5 784.0Hz (Right)
    ]

    enriched, _lcr = analyze_note_band_stereo_pan(wav_path, notes)
    assert enriched[0].pan_score < -0.5
    assert enriched[1].pan_score < -0.5
    assert enriched[2].pan_score > 0.5
    assert enriched[3].pan_score > 0.5

    lead, rhythm, stats = split_guitar_notes(notes, audio_path=wav_path)
    assert stats["split_strategy"] == "stereo_pan_primary"
    assert {n.pitch for n in lead} == {76, 79}
    assert {n.pitch for n in rhythm} == {59, 64}


def test_priority2_center_50ms_chord_vs_lead_and_priority3_fretboard_collision() -> None:
    # Center-panned (pan_score=0): 2-note chord within 40ms + high solo melody
    notes = [
        NoteEvent(pitch=40, start=0.0, end=0.8, velocity=95, pan_score=0.0),
        NoteEvent(pitch=47, start=0.035, end=0.8, velocity=92, pan_score=0.0),
        NoteEvent(pitch=76, start=0.02, end=0.4, velocity=110, pan_score=0.0),
        NoteEvent(pitch=79, start=0.45, end=0.8, velocity=112, pan_score=0.0),
    ]
    lead, rhythm, _stats = split_guitar_notes(notes)
    assert {n.pitch for n in lead} == {76, 79}
    assert {n.pitch for n in rhythm} == {40, 47}
