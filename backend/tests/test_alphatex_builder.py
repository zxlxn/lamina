from __future__ import annotations

import pytest

from app.services.midi.alphatex_builder import build_alphatex
from app.services.midi.types import NoteEvent


def test_build_alphatex_guitar_and_bass() -> None:
    guitar_notes = [
        NoteEvent(pitch=40, start=0.0, end=0.5, velocity=95),
        NoteEvent(pitch=47, start=0.0, end=0.5, velocity=92),
        NoteEvent(pitch=64, start=0.5, end=1.0, velocity=100),
    ]
    res_g = build_alphatex(guitar_notes, track_name="guitar_lead", bpm=120.0)
    assert res_g["bpm"] == 120.0
    assert res_g["bar_duration_sec"] == pytest.approx(2.0, abs=1e-6)
    assert res_g["total_bars"] >= 1
    assert res_g["note_count"] == 3
    assert "\\tempo 120" in res_g["alphatex"]
    assert "\\tuning (E4 B3 G3 D3 A2 E2)" in res_g["alphatex"]
    assert "|" in res_g["alphatex"]
    assert len(res_g["fingerings"]) == 3

    bass_notes = [
        NoteEvent(pitch=28, start=0.0, end=0.5, velocity=100),
        NoteEvent(pitch=33, start=0.5, end=1.0, velocity=95),
    ]
    res_b = build_alphatex(bass_notes, track_name="bass", bpm=120.0)
    assert "\\tuning (G2 D2 A1 E1)" in res_b["alphatex"]
    assert "\\clef F4" in res_b["alphatex"]
    assert len(res_b["fingerings"]) == 2


def test_build_alphatex_piano_vocals_and_drums() -> None:
    piano_notes = [
        NoteEvent(pitch=60, start=0.0, end=0.5, velocity=90),
        NoteEvent(pitch=64, start=0.0, end=0.5, velocity=90),
        NoteEvent(pitch=67, start=0.0, end=0.5, velocity=90),
    ]
    res_p = build_alphatex(piano_notes, track_name="piano", bpm=120.0)
    assert "\\tuning (piano)" in res_p["alphatex"]
    assert "C4" in res_p["alphatex"]
    assert "|" in res_p["alphatex"]

    drum_notes = [
        NoteEvent(pitch=36, start=0.0, end=0.2, velocity=110),
        NoteEvent(pitch=42, start=0.0, end=0.2, velocity=90),
        NoteEvent(pitch=38, start=0.5, end=0.7, velocity=105),
        NoteEvent(pitch=49, start=1.0, end=1.4, velocity=115),
    ]
    res_d = build_alphatex(drum_notes, track_name="drums", bpm=120.0)
    assert "\\instrument percussion" in res_d["alphatex"]
    assert "\\articulation defaults" in res_d["alphatex"]
    assert "kickhit" in res_d["alphatex"]
    assert "snarehit" in res_d["alphatex"]
    assert "hihatclosed" in res_d["alphatex"]
    assert "crashhighhit" in res_d["alphatex"]


def test_build_alphatex_empty_track_is_safe_whole_rest() -> None:
    res_empty = build_alphatex([], track_name="guitar_rhythm", bpm=120.0)
    assert res_empty["total_bars"] == 1
    assert res_empty["note_count"] == 0
    assert "r.1 |" in res_empty["alphatex"]
    assert len(res_empty["bars"]) == 1
