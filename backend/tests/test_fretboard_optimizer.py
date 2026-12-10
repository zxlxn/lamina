from __future__ import annotations

from app.services.midi.fretboard_optimizer import (
    BASS_TUNING,
    GUITAR_TUNING,
    optimize_fretboard,
)
from app.services.midi.types import NoteEvent


def test_guitar_viterbi_no_string_collision_and_5_fret_span() -> None:
    # E power chord (E2=40, B2=47, E3=52) + low-position scale run
    notes = [
        NoteEvent(pitch=40, start=0.0, end=0.5, velocity=95),
        NoteEvent(pitch=47, start=0.0, end=0.5, velocity=92),
        NoteEvent(pitch=52, start=0.0, end=0.5, velocity=90),
        NoteEvent(pitch=52, start=0.5, end=0.75, velocity=88),
        NoteEvent(pitch=54, start=0.75, end=1.0, velocity=88),
        NoteEvent(pitch=55, start=1.0, end=1.25, velocity=88),
        NoteEvent(pitch=57, start=1.25, end=1.5, velocity=90),
        NoteEvent(pitch=59, start=1.5, end=1.75, velocity=92),
    ]

    fretted = optimize_fretboard(notes, instrument="guitar")
    assert len(fretted) == len(notes)

    for fn in fretted:
        assert 1 <= fn.string <= 6
        assert 0 <= fn.fret <= 22
        assert GUITAR_TUNING[fn.string] + fn.fret == fn.pitch

    # Chord at t=0.0 must use 3 strictly distinct strings and span <= 5 frets
    chord_notes = [fn for fn in fretted if abs(fn.start - 0.0) < 1e-4]
    assert len({fn.string for fn in chord_notes}) == 3
    fretted_pos = [fn.fret for fn in chord_notes if fn.fret > 0]
    if fretted_pos:
        assert max(fretted_pos) - min(fretted_pos) <= 5

    # Low-position continuity: scale run stays below fret 9 (no wild jump to fret 15+)
    scale_notes = [fn for fn in fretted if fn.start >= 0.5]
    assert all(fn.fret <= 7 for fn in scale_notes)


def test_bass_4_string_tuning_and_open_strings() -> None:
    notes = [
        NoteEvent(pitch=28, start=0.0, end=0.5, velocity=100),  # E1 open 4th
        NoteEvent(pitch=33, start=0.5, end=1.0, velocity=100),  # A1 open 3rd
        NoteEvent(pitch=38, start=1.0, end=1.5, velocity=98),   # D2 open 2nd
        NoteEvent(pitch=43, start=1.5, end=2.0, velocity=96),   # G2 open 1st
        NoteEvent(pitch=45, start=2.0, end=2.5, velocity=96),   # A2 -> 1st fret 2
    ]

    fretted = optimize_fretboard(notes, instrument="bass")
    assert len(fretted) == len(notes)
    for fn in fretted:
        assert 1 <= fn.string <= 4
        assert 0 <= fn.fret <= 22
        assert BASS_TUNING[fn.string] + fn.fret == fn.pitch

    assert (fretted[0].string, fretted[0].fret) == (4, 0)
    assert (fretted[1].string, fretted[1].fret) == (3, 0)


def test_optimize_fretboard_empty_returns_empty() -> None:
    assert optimize_fretboard([], instrument="guitar") == []
    assert optimize_fretboard([], instrument="bass") == []
