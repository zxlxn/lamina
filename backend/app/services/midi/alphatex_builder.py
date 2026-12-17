from __future__ import annotations

import math
from typing import Any

from app.schemas import GuitarTuningId, GuitarTuningOption, MidiTrackName
from app.services.midi.exporter import GM_PROGRAMS
from app.services.midi.fretboard_optimizer import (
    GUITAR_ALPHATEX_TUNINGS,
    FrettedNote,
    detect_guitar_tuning,
    optimize_fretboard,
)
from app.services.midi.types import NoteEvent

_NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
_DUR_SLOTS = [(16, "1"), (8, "2"), (4, "4"), (2, "8"), (1, "16")]

# Verified against @coderline/alphatab@1.9.0 AlphaTexImporter semantic rules
_DRUM_ARTICULATIONS: dict[int, str] = {
    35: "kickhit",
    36: "kickhit",
    37: "snaresidestick",
    38: "snarehit",
    39: "handclaphit",
    40: "snarehit",
    41: "lowfloortomhit",
    42: "hihatclosed",
    43: "lowfloortomhit",
    44: "pedalhihathit",
    45: "lowtomhit",
    46: "hihatopen",
    47: "midtomhit",
    48: "hightomhit",
    49: "crashhighhit",
    50: "hightomhit",
    51: "ridemiddle",
    53: "ridebell",
    55: "splashhit",
    57: "crashmediumhit",
    59: "rideedge",
}


def _midi_to_alphatex_note(pitch: int) -> str:
    pc = _NOTE_NAMES[pitch % 12]
    octave = (pitch // 12) - 1
    return f"{pc}{octave}"


def _emit_rests(slots: int) -> list[str]:
    tokens: list[str] = []
    remaining = slots
    for unit_slots, dur_label in _DUR_SLOTS:
        while remaining >= unit_slots:
            tokens.append(f"r.{dur_label}")
            remaining -= unit_slots
    return tokens


def _largest_dur_token(max_slots: int) -> tuple[int, str]:
    for unit_slots, dur_label in _DUR_SLOTS:
        if max_slots >= unit_slots:
            return unit_slots, dur_label
    return 1, "16"


def _build_header(
    track_name: MidiTrackName,
    bpm: int,
    notes: list[NoteEvent],
    title: str,
    resolved_guitar_tuning: GuitarTuningId = "standard",
) -> list[str]:
    program, is_drum, label = GM_PROGRAMS[track_name]
    safe_title = (title or label).replace('"', "'")
    lines = [
        f'\\title "{safe_title}"',
        f"\\tempo {bpm}",
        "\\ts (4 4)",
        f'\\track "{label}"',
    ]
    if is_drum:
        lines.extend(
            [
                "\\instrument percussion",
                "\\clef neutral",
                "\\articulation defaults",
            ]
        )
    elif track_name in ("guitar_lead", "guitar_rhythm", "guitar"):
        tuning_str = GUITAR_ALPHATEX_TUNINGS.get(
            resolved_guitar_tuning, "(E4 B3 G3 D3 A2 E2)"
        )
        lines.extend(
            [
                f"\\instrument {program}",
                f"\\tuning {tuning_str}",
            ]
        )
    elif track_name == "bass":
        lines.extend(
            [
                f"\\instrument {program}",
                "\\clef F4",
                "\\tuning (G2 D2 A1 E1)",
            ]
        )
    else:
        median_pitch = (
            sorted(n.pitch for n in notes)[len(notes) // 2] if notes else 60
        )
        clef = "F4" if median_pitch < 55 else "G2"
        lines.extend(
            [
                f"\\instrument {program}",
                f"\\clef {clef}",
                "\\tuning (piano)",
            ]
        )
    return lines


def _build_bar_intervals(
    notes: list[NoteEvent],
    bar_duration_sec: float,
    downbeat_times: list[float] | None,
) -> list[tuple[float, float]] | None:
    """Build piecewise bar [start, end] intervals when Beat This! downbeat_times are present."""
    clean_db = sorted(float(d) for d in (downbeat_times or []) if d >= 0.0)
    dedup_db: list[float] = []
    for d in clean_db:
        if not dedup_db or d - dedup_db[-1] > 0.25:
            dedup_db.append(d)
    if len(dedup_db) < 2:
        return None

    intervals: list[tuple[float, float]] = []
    first_bar = min(bar_duration_sec * 1.5, max(0.3, dedup_db[1] - dedup_db[0]))
    if dedup_db[0] >= 0.35 * bar_duration_sec and any(
        n.start < dedup_db[0] - 0.05 for n in notes
    ):
        cursor = dedup_db[0]
        pre: list[tuple[float, float]] = []
        while cursor > 0.05:
            prev = max(0.0, cursor - first_bar)
            pre.append((prev, cursor))
            cursor = prev
        pre.reverse()
        intervals.extend(pre)

    for idx in range(len(dedup_db) - 1):
        intervals.append((dedup_db[idx], dedup_db[idx + 1]))

    last_bar = min(bar_duration_sec * 1.5, max(0.3, dedup_db[-1] - dedup_db[-2]))
    max_note_end = max((n.end for n in notes), default=0.0)
    tail_t = dedup_db[-1]
    while tail_t <= max_note_end + 1e-4:
        nxt = tail_t + last_bar
        intervals.append((tail_t, nxt))
        tail_t = nxt
    return intervals


def _time_span_to_slots(
    start_sec: float,
    end_sec: float,
    slot_sec: float,
    bar_intervals: list[tuple[float, float]] | None,
) -> tuple[int, int]:
    """Map [start_sec, end_sec] to (global_16th_slot, duration_slots)."""
    if not bar_intervals:
        s_idx = max(0, int(round(start_sec / slot_sec)))
        dur_slots = max(1, min(16, int(round((end_sec - start_sec) / slot_sec))))
        return s_idx, dur_slots

    if start_sec < bar_intervals[0][0]:
        b0_start, b0_end = bar_intervals[0]
        b0_slot_sec = max(0.01, b0_end - b0_start) / 16.0
        dur_slots = max(1, min(16, int(round((end_sec - start_sec) / b0_slot_sec))))
        return 0, dur_slots

    bar_idx = len(bar_intervals) - 1
    for i, (b_start, b_end) in enumerate(bar_intervals):
        if b_start <= start_sec < b_end:
            bar_idx = i
            break

    b_start, b_end = bar_intervals[bar_idx]
    b_slot_sec = max(0.01, b_end - b_start) / 16.0
    local_slot = int(round((start_sec - b_start) / b_slot_sec))
    if local_slot >= 16 and bar_idx + 1 < len(bar_intervals):
        bar_idx += 1
        local_slot = 0
        b_start, b_end = bar_intervals[bar_idx]
        b_slot_sec = max(0.01, b_end - b_start) / 16.0
    else:
        local_slot = max(0, min(15, local_slot))

    dur_slots = max(1, min(16, int(round((end_sec - start_sec) / b_slot_sec))))
    return bar_idx * 16 + local_slot, dur_slots


def build_alphatex(
    notes: list[NoteEvent],
    track_name: MidiTrackName,
    bpm: float,
    title: str = "",
    tuning_id: GuitarTuningOption = "auto",
    downbeat_times: list[float] | None = None,
) -> dict[str, Any]:
    """Convert NoteEvent list for any track into valid AlphaTex + bar timings."""
    effective_bpm = float(bpm) if bpm > 0.0 else 120.0
    int_bpm = max(20, min(320, int(round(effective_bpm))))
    bar_duration_sec = (4.0 * 60.0) / effective_bpm
    slot_sec = bar_duration_sec / 16.0

    is_guitar = track_name in ("guitar_lead", "guitar_rhythm", "guitar")
    resolved_guitar_tuning: GuitarTuningId = "standard"
    if is_guitar:
        if tuning_id in ("standard", "eb_standard", "drop_d"):
            resolved_guitar_tuning = tuning_id  # type: ignore[assignment]
        else:
            resolved_guitar_tuning = detect_guitar_tuning(notes)

    fingerings: list[FrettedNote] = []
    header_lines = _build_header(
        track_name,
        int_bpm,
        notes,
        title,
        resolved_guitar_tuning=resolved_guitar_tuning,
    )

    if not notes:
        bars = [
            {
                "index": 0,
                "start_sec": 0.0,
                "end_sec": round(bar_duration_sec, 4),
            }
        ]
        alphatex = "\n".join(header_lines + ["r.1 |"])
        return {
            "track": track_name,
            "bpm": effective_bpm,
            "bar_duration_sec": round(bar_duration_sec, 6),
            "total_bars": 1,
            "note_count": 0,
            "bars": bars,
            "alphatex": alphatex,
            "fingerings": [],
            "tuning_id": resolved_guitar_tuning if is_guitar else None,
        }

    bar_intervals = _build_bar_intervals(notes, bar_duration_sec, downbeat_times)

    # Quantize to 16th-note grid slots per bar
    slot_events: dict[int, tuple[list[str], int]] = {}
    max_slot_seen = 0

    if track_name in ("guitar_lead", "guitar_rhythm", "guitar", "bass"):
        inst_kind = "bass" if track_name == "bass" else "guitar"
        fingerings = optimize_fretboard(
            notes,
            instrument=inst_kind,
            tuning_id=resolved_guitar_tuning if is_guitar else None,
        )
        grouped: dict[int, list[FrettedNote]] = {}
        for fn in fingerings:
            s_idx, _ = _time_span_to_slots(fn.start, fn.end, slot_sec, bar_intervals)
            grouped.setdefault(s_idx, []).append(fn)

        for s_idx, group in grouped.items():
            by_string: dict[int, FrettedNote] = {}
            for fn in group:
                if fn.string not in by_string:
                    by_string[fn.string] = fn
            tokens = [f"{fn.fret}.{fn.string}" for fn in sorted(by_string.values(), key=lambda x: x.string)]
            rep_start = min(fn.start for fn in group)
            rep_end = max(fn.end for fn in group)
            _, dur_slots = _time_span_to_slots(rep_start, rep_end, slot_sec, bar_intervals)
            slot_events[s_idx] = (tokens, dur_slots)
            max_slot_seen = max(max_slot_seen, s_idx + 1)
    elif track_name == "drums":
        grouped_d: dict[int, list[NoteEvent]] = {}
        for n in notes:
            s_idx, _ = _time_span_to_slots(n.start, n.end, slot_sec, bar_intervals)
            grouped_d.setdefault(s_idx, []).append(n)
        for s_idx, group in grouped_d.items():
            artics = list(
                dict.fromkeys(
                    _DRUM_ARTICULATIONS.get(n.pitch, "snarehit") for n in group
                )
            )
            slot_events[s_idx] = (artics, 1)
            max_slot_seen = max(max_slot_seen, s_idx + 1)
    else:
        grouped_p: dict[int, list[NoteEvent]] = {}
        for n in notes:
            s_idx, _ = _time_span_to_slots(n.start, n.end, slot_sec, bar_intervals)
            grouped_p.setdefault(s_idx, []).append(n)
        for s_idx, group in grouped_p.items():
            pitches = sorted({max(0, min(127, n.pitch)) for n in group})
            tokens = [_midi_to_alphatex_note(p) for p in pitches]
            rep_start = min(n.start for n in group)
            rep_end = max(n.end for n in group)
            _, dur_slots = _time_span_to_slots(rep_start, rep_end, slot_sec, bar_intervals)
            slot_events[s_idx] = (tokens, dur_slots)
            max_slot_seen = max(max_slot_seen, s_idx + 1)

    total_bars = max(1, int(math.ceil(max_slot_seen / 16.0)))
    bars: list[dict[str, Any]] = []
    bar_strings: list[str] = []

    for bar_idx in range(total_bars):
        bar_start_slot = bar_idx * 16
        bar_end_slot = bar_start_slot + 16
        if bar_intervals and bar_idx < len(bar_intervals):
            b_start, b_end = bar_intervals[bar_idx]
        else:
            b_start = bar_idx * bar_duration_sec
            b_end = (bar_idx + 1) * bar_duration_sec
        bars.append(
            {
                "index": bar_idx,
                "start_sec": round(b_start, 4),
                "end_sec": round(b_end, 4),
            }
        )

        # Collect event offsets in [0..15] within this bar
        local_offsets = sorted(
            s - bar_start_slot
            for s in slot_events
            if bar_start_slot <= s < bar_end_slot
        )
        if not local_offsets:
            bar_strings.append("r.1 |")
            continue

        tokens_out: list[str] = []
        cursor = 0
        for idx, offset in enumerate(local_offsets):
            if offset > cursor:
                tokens_out.extend(_emit_rests(offset - cursor))
                cursor = offset

            next_offset = (
                local_offsets[idx + 1] if idx + 1 < len(local_offsets) else 16
            )
            avail = max(1, next_offset - cursor)
            note_tokens, desired_dur = slot_events[bar_start_slot + offset]
            dur_slots, dur_label = _largest_dur_token(min(avail, desired_dur))

            if len(note_tokens) == 1:
                tokens_out.append(f"{note_tokens[0]}.{dur_label}")
            else:
                tokens_out.append(f"({' '.join(note_tokens)}).{dur_label}")
            cursor += dur_slots

        if cursor < 16:
            tokens_out.extend(_emit_rests(16 - cursor))

        bar_strings.append(" ".join(tokens_out) + " |")

    body_lines: list[str] = []
    for i in range(0, len(bar_strings), 4):
        body_lines.append(" ".join(bar_strings[i : i + 4]))

    alphatex = "\n".join(header_lines + body_lines)
    return {
        "track": track_name,
        "bpm": effective_bpm,
        "bar_duration_sec": round(bar_duration_sec, 6),
        "total_bars": total_bars,
        "note_count": len(notes),
        "bars": bars,
        "alphatex": alphatex,
        "fingerings": [
            {
                "pitch": fn.pitch,
                "start": round(fn.start, 4),
                "end": round(fn.end, 4),
                "string": fn.string,
                "fret": fn.fret,
                "velocity": fn.velocity,
            }
            for fn in fingerings
        ],
        "tuning_id": resolved_guitar_tuning if is_guitar else None,
    }
