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


def build_alphatex(
    notes: list[NoteEvent],
    track_name: MidiTrackName,
    bpm: float,
    title: str = "",
    tuning_id: GuitarTuningOption = "auto",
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
            s_idx = max(0, int(round(fn.start / slot_sec)))
            grouped.setdefault(s_idx, []).append(fn)

        for s_idx, group in grouped.items():
            # Keep distinct strings per slot
            by_string: dict[int, FrettedNote] = {}
            for fn in group:
                if fn.string not in by_string:
                    by_string[fn.string] = fn
            tokens = [f"{fn.fret}.{fn.string}" for fn in sorted(by_string.values(), key=lambda x: x.string)]
            dur_slots = max(
                1,
                min(
                    16,
                    int(round(max(fn.end - fn.start for fn in group) / slot_sec)),
                ),
            )
            slot_events[s_idx] = (tokens, dur_slots)
            max_slot_seen = max(max_slot_seen, s_idx + 1)
    elif track_name == "drums":
        grouped_d: dict[int, list[NoteEvent]] = {}
        for n in notes:
            s_idx = max(0, int(round(n.start / slot_sec)))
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
            s_idx = max(0, int(round(n.start / slot_sec)))
            grouped_p.setdefault(s_idx, []).append(n)
        for s_idx, group in grouped_p.items():
            pitches = sorted({max(0, min(127, n.pitch)) for n in group})
            tokens = [_midi_to_alphatex_note(p) for p in pitches]
            dur_slots = max(
                1,
                min(
                    16,
                    int(round(max(n.end - n.start for n in group) / slot_sec)),
                ),
            )
            slot_events[s_idx] = (tokens, dur_slots)
            max_slot_seen = max(max_slot_seen, s_idx + 1)

    total_bars = max(1, int(math.ceil(max_slot_seen / 16.0)))
    bars: list[dict[str, Any]] = []
    bar_strings: list[str] = []

    for bar_idx in range(total_bars):
        bar_start_slot = bar_idx * 16
        bar_end_slot = bar_start_slot + 16
        bars.append(
            {
                "index": bar_idx,
                "start_sec": round(bar_idx * bar_duration_sec, 4),
                "end_sec": round((bar_idx + 1) * bar_duration_sec, 4),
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
