from __future__ import annotations

from dataclasses import dataclass
from itertools import product
from typing import Literal

from app.schemas import GuitarTuningId, GuitarTuningOption
from app.services.midi.types import NoteEvent

# AlphaTab string numbering: 1 = highest pitch string, N = lowest pitch string
GUITAR_TUNING: dict[int, int] = {
    1: 64,  # E4
    2: 59,  # B3
    3: 55,  # G3
    4: 50,  # D3
    5: 45,  # A2
    6: 40,  # E2
}

GUITAR_TUNINGS: dict[GuitarTuningId, dict[int, int]] = {
    "standard": dict(GUITAR_TUNING),
    "eb_standard": {
        1: 63,  # D#4 / Eb4
        2: 58,  # A#3 / Bb3
        3: 54,  # F#3 / Gb3
        4: 49,  # C#3 / Db3
        5: 44,  # G#2 / Ab2
        6: 39,  # D#2 / Eb2
    },
    "drop_d": {
        1: 64,  # E4
        2: 59,  # B3
        3: 55,  # G3
        4: 50,  # D3
        5: 45,  # A2
        6: 38,  # D2
    },
}

GUITAR_ALPHATEX_TUNINGS: dict[GuitarTuningId, str] = {
    "standard": "(E4 B3 G3 D3 A2 E2)",
    "eb_standard": "(D#4 A#3 F#3 C#3 G#2 D#2)",
    "drop_d": "(E4 B3 G3 D3 A2 D2)",
}

BASS_TUNING: dict[int, int] = {
    1: 43,  # G2
    2: 38,  # D2
    3: 33,  # A1
    4: 28,  # E1
}

MAX_FRET = 22
MAX_HAND_SPAN = 5


@dataclass(slots=True)
class FrettedNote:
    pitch: int
    start: float
    end: float
    string: int
    fret: int
    velocity: int


def detect_guitar_tuning(notes: list[NoteEvent]) -> GuitarTuningId:
    """Detect whether Standard (E2), Eb Standard (Eb2), or Drop D (D2) best fits guitar notes."""
    if not notes:
        return "standard"

    low_notes = [int(n.pitch) for n in notes if 36 <= int(n.pitch) <= 55]
    if not low_notes:
        return "standard"

    count_d2 = sum(1 for p in low_notes if p == 38)
    count_eb2 = sum(1 for p in low_notes if p == 39)
    count_e2 = sum(1 for p in low_notes if p == 40)
    count_below_e2 = sum(1 for p in low_notes if p < 40)

    if count_below_e2 == 0:
        return "standard"

    # Drop D power chords frequently pair D2 (38) + A2 (45) + D3 (50)
    count_d5_support = sum(1 for p in low_notes if p in (45, 50))
    # Eb Standard pairs Eb2 (39) with Ab2 (44), Db3 (49), Bb2 (46)
    count_eb_support = sum(1 for p in low_notes if p in (44, 46, 49))

    if count_eb2 > count_d2 and (count_eb2 >= 2 or count_eb_support > count_d5_support):
        return "eb_standard"
    if count_d2 >= 2 or (count_d2 >= 1 and count_e2 == 0):
        return "drop_d"
    if count_eb2 >= 1 and count_e2 == 0:
        return "eb_standard"
    return "standard"


def _fold_pitch_to_tuning_range(pitch: int, tuning: dict[int, int]) -> int:
    min_pitch = min(tuning.values())
    max_pitch = max(tuning.values()) + MAX_FRET
    p = int(pitch)
    while p < min_pitch:
        p += 12
    while p > max_pitch:
        p -= 12
    return max(min_pitch, min(max_pitch, p))


def _cluster_notes(
    notes: list[NoteEvent], onset_tol_s: float = 0.035
) -> list[list[NoteEvent]]:
    if not notes:
        return []
    ordered = sorted(notes, key=lambda n: (n.start, n.pitch))
    clusters: list[list[NoteEvent]] = [[ordered[0]]]
    anchor = ordered[0].start
    for note in ordered[1:]:
        if abs(note.start - anchor) <= onset_tol_s:
            clusters[-1].append(note)
        else:
            clusters.append([note])
            anchor = note.start
    return clusters


def _shape_bonus(
    combo: tuple[tuple[NoteEvent, int, int, int], ...],
    tuning_id: GuitarTuningId | None,
) -> float:
    """Reward standard guitar power chords and barre chords to prevent split high-fret voicings."""
    if len(combo) < 2:
        return 0.0

    # Sort descending by string number (lowest-pitched string first)
    by_str_desc = sorted(combo, key=lambda item: item[2], reverse=True)
    strings = [item[2] for item in by_str_desc]
    frets = [item[3] for item in by_str_desc]
    pitches = [item[1] for item in by_str_desc]

    contiguous = all(strings[i] - strings[i + 1] == 1 for i in range(len(strings) - 1))
    if not contiguous:
        return 0.0

    # Power chord shape (root + 5th, optionally + octave)
    if len(combo) in (2, 3):
        intervals = [pitches[i] - pitches[0] for i in range(len(pitches))]
        if intervals in ([0, 7], [0, 7, 12]):
            if tuning_id == "drop_d" and strings[0] == 6 and len(set(frets)) == 1:
                return -0.8
            if frets[1] == frets[0] + 2 and (len(frets) == 2 or frets[2] == frets[0] + 2):
                return -0.8

    # Standard barre chord shape (3+ contiguous strings sharing anchor barre fret)
    if len(combo) >= 3:
        min_f = min(frets)
        max_f = max(frets)
        if min_f > 0 and (max_f - min_f) <= 3 and sum(1 for f in frets if f == min_f) >= 2:
            return -0.8

    return 0.0


def _enumerate_cluster_states(
    cluster: list[NoteEvent],
    tuning: dict[int, int],
    tuning_id: GuitarTuningId | None = None,
    max_states: int = 24,
) -> list[tuple[tuple[FrettedNote, ...], float, float | None]]:
    """Return candidate (assignments, emission_cost, hand_pos) tuples for a simultaneous cluster."""
    num_strings = len(tuning)
    ordered_cluster = sorted(cluster, key=lambda n: n.pitch)
    if len(ordered_cluster) > num_strings:
        ordered_cluster = ordered_cluster[: num_strings - 1] + [ordered_cluster[-1]]

    per_note_candidates: list[list[tuple[NoteEvent, int, int, int]]] = []
    for note in ordered_cluster:
        folded_pitch = _fold_pitch_to_tuning_range(note.pitch, tuning)
        cands: list[tuple[NoteEvent, int, int, int]] = []
        for s_num, open_midi in tuning.items():
            fret = folded_pitch - open_midi
            if 0 <= fret <= MAX_FRET:
                cands.append((note, folded_pitch, s_num, fret))
        if cands:
            per_note_candidates.append(cands)

    if not per_note_candidates:
        return []

    within_span: list[tuple[tuple[FrettedNote, ...], float, float | None]] = []
    fallback_all: list[tuple[tuple[FrettedNote, ...], float, float | None]] = []

    for combo in product(*per_note_candidates):
        strings = [item[2] for item in combo]
        if len(set(strings)) != len(strings):
            continue  # String collision forbidden

        frets = [item[3] for item in combo]
        nonzero_frets = [f for f in frets if f > 0]
        span = (max(nonzero_frets) - min(nonzero_frets)) if len(nonzero_frets) >= 2 else 0
        hand_pos = (
            sum(nonzero_frets) / len(nonzero_frets) if nonzero_frets else None
        )

        # Emission cost: prefer open strings, lower neck positions, compact chords & idiomatic shapes
        open_count = sum(1 for f in frets if f == 0)
        fret_cost = sum(0.15 if f == 0 else 0.40 + 0.14 * f for f in frets)
        span_cost = 0.85 * span + (12.0 if span > MAX_HAND_SPAN else 0.0)
        string_span = (max(strings) - min(strings)) + 1
        gap_penalty = 0.35 * max(0, string_span - len(strings))
        chord_bonus = _shape_bonus(combo, tuning_id) if tuning_id is not None else 0.0
        emission = fret_cost + span_cost + gap_penalty - 0.12 * open_count + chord_bonus

        fretted_tuple = tuple(
            FrettedNote(
                pitch=item[1],
                start=item[0].start,
                end=item[0].end,
                string=item[2],
                fret=item[3],
                velocity=item[0].velocity,
            )
            for item in combo
        )
        entry = (fretted_tuple, emission, hand_pos)
        fallback_all.append(entry)
        if span <= MAX_HAND_SPAN:
            within_span.append(entry)

    pool = within_span if within_span else fallback_all
    pool.sort(key=lambda e: e[1])
    return pool[:max_states]


def optimize_fretboard(
    notes: list[NoteEvent],
    instrument: Literal["guitar", "bass"] = "guitar",
    tuning_id: GuitarTuningOption | None = None,
) -> list[FrettedNote]:
    """Assign playable (string, fret) fingerings minimizing dt-weighted left-hand travel via Viterbi DP."""
    if not notes:
        return []

    resolved_tuning_id: GuitarTuningId | None = None
    if instrument == "guitar":
        if tuning_id in ("standard", "eb_standard", "drop_d"):
            resolved_tuning_id = tuning_id  # type: ignore[assignment]
        else:
            resolved_tuning_id = detect_guitar_tuning(notes)
        tuning = GUITAR_TUNINGS[resolved_tuning_id]
    else:
        tuning = BASS_TUNING

    clusters = _cluster_notes(notes)
    step_states = [
        _enumerate_cluster_states(cluster, tuning, tuning_id=resolved_tuning_id)
        for cluster in clusters
    ]
    step_states = [states for states in step_states if states]
    if not step_states:
        return []

    n_steps = len(step_states)
    dp_cost: list[list[float]] = []
    dp_prev: list[list[int]] = []
    dp_hand: list[list[float]] = []

    first_costs: list[float] = []
    first_hands: list[float] = []
    for _assign, emission, hand_pos in step_states[0]:
        first_costs.append(emission)
        first_hands.append(hand_pos if hand_pos is not None else 0.0)
    dp_cost.append(first_costs)
    dp_prev.append([-1] * len(step_states[0]))
    dp_hand.append(first_hands)

    # Forward pass with dt-weighted hand shift & same-pitch same-string continuity bonus
    for step_idx in range(1, n_steps):
        curr_states = step_states[step_idx]
        prev_states = step_states[step_idx - 1]
        prev_costs = dp_cost[step_idx - 1]
        prev_hands = dp_hand[step_idx - 1]

        curr_start = min(fn.start for fn in curr_states[0][0])
        prev_start = min(fn.start for fn in prev_states[0][0])
        dt = max(0.12, curr_start - prev_start)

        curr_costs: list[float] = []
        curr_prev: list[int] = []
        curr_hands: list[float] = []

        for assign_c, emission_c, hand_c in curr_states:
            mean_str_c = sum(fn.string for fn in assign_c) / len(assign_c)
            curr_pairs = {(fn.pitch, fn.string, fn.fret) for fn in assign_c}
            best_total = float("inf")
            best_p_idx = 0
            best_hand = hand_c if hand_c is not None else 0.0

            for p_idx, (assign_p, _em_p, _hand_p) in enumerate(prev_states):
                prev_hand_val = prev_hands[p_idx]
                eff_hand_c = hand_c if hand_c is not None else prev_hand_val
                mean_str_p = sum(fn.string for fn in assign_p) / len(assign_p)

                hand_move = abs(eff_hand_c - prev_hand_val) / dt
                string_move = 0.25 * abs(mean_str_c - mean_str_p)

                prev_pairs = {(fn.pitch, fn.string, fn.fret) for fn in assign_p}
                same_note_bonus = -0.6 if (curr_pairs & prev_pairs) else 0.0

                total = (
                    prev_costs[p_idx]
                    + emission_c
                    + hand_move
                    + string_move
                    + same_note_bonus
                )

                if total < best_total:
                    best_total = total
                    best_p_idx = p_idx
                    best_hand = eff_hand_c

            curr_costs.append(best_total)
            curr_prev.append(best_p_idx)
            curr_hands.append(best_hand)

        dp_cost.append(curr_costs)
        dp_prev.append(curr_prev)
        dp_hand.append(curr_hands)

    # Backtrack optimal path
    last_costs = dp_cost[-1]
    best_idx = min(range(len(last_costs)), key=lambda i: last_costs[i])
    chosen_indices = [0] * n_steps
    for step_idx in range(n_steps - 1, -1, -1):
        chosen_indices[step_idx] = best_idx
        best_idx = dp_prev[step_idx][best_idx]

    result: list[FrettedNote] = []
    for step_idx, state_idx in enumerate(chosen_indices):
        result.extend(step_states[step_idx][state_idx][0])

    return sorted(result, key=lambda fn: (fn.start, fn.string, fn.pitch))
