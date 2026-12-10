from __future__ import annotations

from typing import Literal

from app.schemas import MidiTrackName, QuantizeGrid
from app.services.midi.types import CleaningStats, NoteEvent

_PITCH_CLASSES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
_MAJOR_INTERVALS = {0, 2, 4, 5, 7, 9, 11}
_MINOR_INTERVALS = {0, 2, 3, 5, 7, 8, 10}

NO_DEFAULT_KEY_SNAP_TRACKS: set[str] = {
    "guitar",
    "guitar_lead",
    "guitar_rhythm",
    "bass",
    "drums",
}


def default_key_snap_for_track(track_name: MidiTrackName | None) -> bool:
    """Disable default key snapping on guitar/bass/drums to preserve rock/blues chromatic riffs."""
    if track_name is None:
        return True
    return track_name not in NO_DEFAULT_KEY_SNAP_TRACKS


def _scale_pitch_classes(tonic: str, mode: Literal["major", "minor"]) -> set[int]:
    normalized = tonic.strip().upper()
    if normalized not in _PITCH_CLASSES:
        tonic_idx = 0
    else:
        tonic_idx = _PITCH_CLASSES.index(normalized)
    intervals = _MAJOR_INTERVALS if mode == "major" else _MINOR_INTERVALS
    return {(tonic_idx + interval) % 12 for interval in intervals}


def _snap_pitch_to_scale(pitch: int, allowed_pcs: set[int]) -> tuple[int, bool]:
    if (pitch % 12) in allowed_pcs:
        return pitch, False
    for delta in (-1, 1, -2, 2):
        candidate = pitch + delta
        if 0 <= candidate <= 127 and (candidate % 12) in allowed_pcs:
            return candidate, True
    return pitch, False


def clean_notes(
    notes: list[NoteEvent],
    bpm: float,
    key_tonic: str,
    key_mode: Literal["major", "minor"],
    ghost_note_cut: bool = True,
    ghost_note_min_ms: float = 50.0,
    quantize: QuantizeGrid = "1/16",
    key_snap: bool | None = None,
    is_drum: bool = False,
    track_name: MidiTrackName | None = None,
) -> tuple[list[NoteEvent], CleaningStats]:
    """Apply ghost-note filtering, BPM grid quantization, and key-scale snapping."""
    raw_count = len(notes)
    removed_ghosts = 0
    quantized_count = 0
    snapped_count = 0

    working: list[NoteEvent] = []
    min_dur_sec = max(0.0, ghost_note_min_ms / 1000.0)
    for note in notes:
        dur = note.end - note.start
        if dur <= 0.0:
            removed_ghosts += 1
            continue
        if ghost_note_cut and (dur < min_dur_sec or note.velocity < 18):
            removed_ghosts += 1
            continue
        working.append(
            NoteEvent(
                pitch=max(0, min(127, int(note.pitch))),
                start=max(0.0, float(note.start)),
                end=max(0.0, float(note.end)),
                velocity=max(1, min(127, int(note.velocity))),
                pan_score=float(note.pan_score),
            )
        )

    effective_bpm = bpm if bpm > 0.0 else 120.0
    if quantize in ("1/8", "1/16"):
        divisor = 2.0 if quantize == "1/8" else 4.0
        grid_step = 60.0 / effective_bpm / divisor
        min_quant_dur = max(0.04, grid_step * 0.5)
        q_notes: list[NoteEvent] = []
        for note in working:
            q_start = round(note.start / grid_step) * grid_step
            q_end = round(note.end / grid_step) * grid_step
            if q_end <= q_start:
                q_end = q_start + min_quant_dur
            if abs(q_start - note.start) > 1e-6 or abs(q_end - note.end) > 1e-6:
                quantized_count += 1
            q_notes.append(
                NoteEvent(
                    pitch=note.pitch,
                    start=round(q_start, 6),
                    end=round(q_end, 6),
                    velocity=note.velocity,
                    pan_score=note.pan_score,
                )
            )
        working = q_notes

    effective_key_snap = (
        default_key_snap_for_track(track_name) if key_snap is None else key_snap
    )
    if effective_key_snap and not is_drum:
        allowed_pcs = _scale_pitch_classes(key_tonic, key_mode)
        s_notes: list[NoteEvent] = []
        for note in working:
            new_pitch, changed = _snap_pitch_to_scale(note.pitch, allowed_pcs)
            if changed:
                snapped_count += 1
            s_notes.append(
                NoteEvent(
                    pitch=new_pitch,
                    start=note.start,
                    end=note.end,
                    velocity=note.velocity,
                    pan_score=note.pan_score,
                )
            )
        working = s_notes

    # Deduplicate identical (pitch, quantized_start) keeping longest/loudest
    dedup: dict[tuple[int, int], NoteEvent] = {}
    for note in sorted(working, key=lambda n: (n.start, n.pitch)):
        key = (note.pitch, round(note.start * 1000))
        existing = dedup.get(key)
        if existing is None:
            dedup[key] = note
        else:
            existing.end = max(existing.end, note.end)
            existing.velocity = max(existing.velocity, note.velocity)

    final_notes = sorted(dedup.values(), key=lambda n: (n.start, n.pitch))
    stats = CleaningStats(
        raw_note_count=raw_count,
        cleaned_note_count=len(final_notes),
        removed_ghost_notes=removed_ghosts,
        snapped_key_notes=snapped_count,
        quantized_notes=quantized_count,
    )
    return final_notes, stats
