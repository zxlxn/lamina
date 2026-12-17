from __future__ import annotations

from bisect import bisect_left
from typing import Literal

from app.schemas import GuitarTone, MidiTrackName, QuantizeGrid
from app.services.midi.guitar_chord_prior import rescore_guitar_chords
from app.services.midi.guitar_preprocess import suppress_guitar_overtone_ghosts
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


def _build_subbeat_grid(
    notes: list[NoteEvent],
    bpm: float,
    divisor: int,
    beat_times: list[float] | None,
    downbeat_offset: float,
    downbeat_times: list[float] | None = None,
) -> list[float]:
    effective_bpm = bpm if bpm > 0.0 else 120.0
    beat_dur = 60.0 / effective_bpm
    sub_step = beat_dur / float(divisor)
    max_time = max((n.end for n in notes), default=0.0) + beat_dur * 2.0

    clean_downbeats = sorted(
        float(d) for d in (downbeat_times or []) if d >= 0.0
    )
    dedup_downbeats: list[float] = []
    for d in clean_downbeats:
        if not dedup_downbeats or d - dedup_downbeats[-1] > 0.25:
            dedup_downbeats.append(d)

    clean_beats = sorted(float(b) for b in (beat_times or []) if b >= 0.0)
    # Deduplicate near-identical beats
    dedup_beats: list[float] = []
    for b in clean_beats:
        if not dedup_beats or b - dedup_beats[-1] > 0.08:
            dedup_beats.append(b)

    if dedup_downbeats:
        if len(dedup_beats) >= 2:
            # Anchor nearest beats to Beat This! downbeats within 45 ms
            anchored = list(dedup_beats)
            for db in dedup_downbeats:
                nearest_idx = min(range(len(anchored)), key=lambda i: abs(anchored[i] - db))
                if abs(anchored[nearest_idx] - db) <= 0.045:
                    anchored[nearest_idx] = db
                else:
                    anchored.append(db)
            anchored.sort()
            dedup_beats = []
            for b in anchored:
                if not dedup_beats or b - dedup_beats[-1] > 0.08:
                    dedup_beats.append(b)
        elif len(dedup_downbeats) >= 2:
            # Interpolate 4 beats per downbeat bar interval
            interp_beats: list[float] = []
            for i in range(len(dedup_downbeats) - 1):
                d0, d1 = dedup_downbeats[i], dedup_downbeats[i + 1]
                for beat_sub in range(4):
                    interp_beats.append(d0 + (d1 - d0) * (beat_sub / 4.0))
            interp_beats.append(dedup_downbeats[-1])
            dedup_beats = interp_beats

    if len(dedup_beats) < 2:
        anchor = (
            dedup_beats[0]
            if len(dedup_beats) == 1
            else (
                dedup_downbeats[0]
                if dedup_downbeats
                else max(0.0, float(downbeat_offset))
            )
        )
        grid: list[float] = []
        t = anchor
        while t - sub_step >= 0.0:
            t -= sub_step
            grid.append(t)
        grid.reverse()
        t = anchor
        while t <= max_time:
            grid.append(t)
            t += sub_step
        return grid

    grid = []
    # Extrapolate backwards before first beat using local/nominal beat interval
    first_interval = min(beat_dur * 2.0, max(0.15, dedup_beats[1] - dedup_beats[0]))
    pre_step = first_interval / float(divisor)
    t_pre = dedup_beats[0] - pre_step
    pre_points: list[float] = []
    while t_pre >= 0.0:
        pre_points.append(t_pre)
        t_pre -= pre_step
    pre_points.reverse()
    grid.extend(pre_points)

    # Piecewise-linear subdivision between consecutive beats
    for i in range(len(dedup_beats) - 1):
        b0 = dedup_beats[i]
        b1 = dedup_beats[i + 1]
        for sub in range(divisor):
            grid.append(b0 + (b1 - b0) * (sub / float(divisor)))
    grid.append(dedup_beats[-1])

    # Extrapolate past last beat
    last_interval = min(beat_dur * 2.0, max(0.15, dedup_beats[-1] - dedup_beats[-2]))
    post_step = last_interval / float(divisor)
    t_post = dedup_beats[-1] + post_step
    while t_post <= max_time:
        grid.append(t_post)
        t_post += post_step

    return grid


def _snap_to_grid(val: float, grid: list[float]) -> float:
    if not grid:
        return val
    idx = bisect_left(grid, val)
    if idx <= 0:
        return grid[0]
    if idx >= len(grid):
        return grid[-1]
    left = grid[idx - 1]
    right = grid[idx]
    return left if (val - left) <= (right - val) else right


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
    beat_times: list[float] | None = None,
    downbeat_offset: float = 0.0,
    guitar_tone: GuitarTone | None = None,
    downbeat_times: list[float] | None = None,
) -> tuple[list[NoteEvent], CleaningStats]:
    """Apply tone-aware ghost filtering, overtone suppression, beat-grid quantization, and key snapping."""
    raw_count = len(notes)
    removed_ghosts = 0
    quantized_count = 0
    snapped_count = 0

    working_input = list(notes)
    is_guitar_track = track_name in ("guitar", "guitar_lead", "guitar_rhythm")
    if is_guitar_track and guitar_tone is not None:
        working_input, removed_harmonics = suppress_guitar_overtone_ghosts(
            working_input, tone=guitar_tone
        )
        removed_ghosts += removed_harmonics
    if is_guitar_track:
        working_input, chord_stats = rescore_guitar_chords(working_input)
        removed_ghosts += chord_stats.get("removed", 0)

    min_dur_sec = max(0.0, ghost_note_min_ms / 1000.0)
    vel_thresh = 18
    if is_guitar_track and guitar_tone == "distorted_electric":
        vel_thresh = 24
        min_dur_sec = max(min_dur_sec, 0.055)
    elif is_guitar_track and guitar_tone == "clean_acoustic":
        vel_thresh = 12
        min_dur_sec = min(min_dur_sec, 0.035)

    working: list[NoteEvent] = []
    for note in working_input:
        dur = note.end - note.start
        if dur <= 0.0:
            removed_ghosts += 1
            continue
        if ghost_note_cut and (dur < min_dur_sec or note.velocity < vel_thresh):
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
    if quantize in ("1/8", "1/16") and working:
        divisor = 2 if quantize == "1/8" else 4
        grid_step = 60.0 / effective_bpm / float(divisor)
        min_quant_dur = max(0.04, grid_step * 0.5)
        grid = _build_subbeat_grid(
            notes=working,
            bpm=effective_bpm,
            divisor=divisor,
            beat_times=beat_times,
            downbeat_offset=downbeat_offset,
            downbeat_times=downbeat_times,
        )
        q_notes: list[NoteEvent] = []
        for note in working:
            q_start = _snap_to_grid(note.start, grid)
            q_end = _snap_to_grid(note.end, grid)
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
