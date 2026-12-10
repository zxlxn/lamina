from __future__ import annotations

import pytest

from app.services.midi.cleaner import clean_notes, default_key_snap_for_track
from app.services.midi.types import NoteEvent


def test_ghost_note_cut_removes_short_and_ultra_quiet_notes() -> None:
    notes = [
        NoteEvent(pitch=60, start=0.0, end=0.02, velocity=90),   # 20ms ghost
        NoteEvent(pitch=62, start=0.5, end=0.545, velocity=85),  # 45ms ghost
        NoteEvent(pitch=64, start=1.0, end=1.40, velocity=10),   # <18 vel noise
        NoteEvent(pitch=67, start=1.5, end=1.62, velocity=88),   # valid 120ms
    ]
    cleaned, stats = clean_notes(
        notes,
        bpm=120.0,
        key_tonic="C",
        key_mode="major",
        ghost_note_cut=True,
        ghost_note_min_ms=50.0,
        quantize="off",
        key_snap=False,
    )
    assert len(cleaned) == 1
    assert cleaned[0].pitch == 67
    assert stats.raw_note_count == 4
    assert stats.removed_ghost_notes == 3


def test_quantize_16th_and_8th_at_120bpm() -> None:
    # At 120 BPM: 1/16 step = 0.125s, 1/8 step = 0.25s
    notes = [
        NoteEvent(pitch=60, start=0.132, end=0.255, velocity=80),
        NoteEvent(pitch=64, start=0.241, end=0.495, velocity=85),
        NoteEvent(pitch=67, start=0.512, end=0.575, velocity=90),
    ]

    q16, _ = clean_notes(
        notes,
        bpm=120.0,
        key_tonic="C",
        key_mode="major",
        ghost_note_cut=False,
        quantize="1/16",
        key_snap=False,
    )
    assert [n.start for n in q16] == pytest.approx([0.125, 0.25, 0.5], abs=1e-6)
    assert all(n.end > n.start for n in q16)

    q8, _ = clean_notes(
        notes,
        bpm=120.0,
        key_tonic="C",
        key_mode="major",
        ghost_note_cut=False,
        quantize="1/8",
        key_snap=False,
    )
    assert q8[0].start == pytest.approx(0.25, abs=1e-6)
    assert q8[1].start == pytest.approx(0.25, abs=1e-6)
    assert q8[2].start == pytest.approx(0.5, abs=1e-6)
    assert all(n.end > n.start for n in q8)


def test_quantize_off_preserves_timestamps() -> None:
    notes = [NoteEvent(pitch=69, start=0.137, end=0.419, velocity=90)]
    cleaned, _ = clean_notes(
        notes,
        bpm=120.0,
        key_tonic="A",
        key_mode="minor",
        ghost_note_cut=False,
        quantize="off",
        key_snap=False,
    )
    assert cleaned[0].start == pytest.approx(0.137, abs=1e-6)
    assert cleaned[0].end == pytest.approx(0.419, abs=1e-6)


def test_key_scale_snap_and_drum_bypass() -> None:
    # A minor = A, B, C, D, E, F, G (pitch classes 9, 11, 0, 2, 4, 5, 7)
    # C#4 (61) is out of key -> snaps to C4 (60) or D4 (62)
    notes = [
        NoteEvent(pitch=61, start=0.0, end=0.4, velocity=80),
        NoteEvent(pitch=69, start=0.5, end=0.9, velocity=85),
    ]
    snapped, stats = clean_notes(
        notes,
        bpm=120.0,
        key_tonic="A",
        key_mode="minor",
        ghost_note_cut=False,
        quantize="off",
        key_snap=True,
        is_drum=False,
    )
    assert snapped[0].pitch in {60, 62}
    assert snapped[1].pitch == 69
    assert stats.snapped_key_notes == 1

    # Drums bypass key scale snap completely (GM 36=C2, 38=D2, 42=F#2 out of C major)
    drum_notes = [
        NoteEvent(pitch=36, start=0.0, end=0.1, velocity=100),
        NoteEvent(pitch=42, start=0.25, end=0.35, velocity=80),
    ]
    drum_cleaned, drum_stats = clean_notes(
        drum_notes,
        bpm=120.0,
        key_tonic="C",
        key_mode="major",
        ghost_note_cut=False,
        quantize="off",
        key_snap=True,
        is_drum=True,
    )
    assert [n.pitch for n in drum_cleaned] == [36, 42]
    assert drum_stats.snapped_key_notes == 0


def test_default_key_snap_false_for_guitar_and_bass_true_for_vocals_piano() -> None:
    for tr in ("guitar", "guitar_lead", "guitar_rhythm", "bass", "drums"):
        assert default_key_snap_for_track(tr) is False
    for tr in ("vocals", "piano", "other"):
        assert default_key_snap_for_track(tr) is True

    # Chromatic C#4 (61) in A minor: untouched when key_snap=None on guitar_lead, snapped on vocals
    chromatic = [NoteEvent(pitch=61, start=0.0, end=0.4, velocity=85)]

    g_notes, g_stats = clean_notes(
        chromatic,
        bpm=120.0,
        key_tonic="A",
        key_mode="minor",
        ghost_note_cut=False,
        quantize="off",
        key_snap=None,
        track_name="guitar_lead",
    )
    assert g_notes[0].pitch == 61
    assert g_stats.snapped_key_notes == 0

    g_forced, g_forced_stats = clean_notes(
        chromatic,
        bpm=120.0,
        key_tonic="A",
        key_mode="minor",
        ghost_note_cut=False,
        quantize="off",
        key_snap=True,
        track_name="guitar_lead",
    )
    assert g_forced[0].pitch in {60, 62}
    assert g_forced_stats.snapped_key_notes == 1

    v_notes, v_stats = clean_notes(
        chromatic,
        bpm=120.0,
        key_tonic="A",
        key_mode="minor",
        ghost_note_cut=False,
        quantize="off",
        key_snap=None,
        track_name="vocals",
    )
    assert v_notes[0].pitch in {60, 62}
    assert v_stats.snapped_key_notes == 1
