from __future__ import annotations

from app.services.midi.types import NoteEvent

# Standard chord templates & guitar tensions (pitch classes relative to root = 0)
_CORE_TEMPLATES: dict[str, frozenset[int]] = {
    "power": frozenset({0, 7}),
    "major": frozenset({0, 4, 7}),
    "minor": frozenset({0, 3, 7}),
    "dim": frozenset({0, 3, 6}),
}

_TENSION_TEMPLATES: dict[str, frozenset[int]] = {
    "dom7": frozenset({0, 4, 7, 10}),
    "maj7": frozenset({0, 4, 7, 11}),
    "min7": frozenset({0, 3, 7, 10}),
    "sus4": frozenset({0, 5, 7}),
    "sus2": frozenset({0, 2, 7}),
    "add9": frozenset({0, 2, 4, 7}),
    "madd9": frozenset({0, 2, 3, 7}),
    "7sus4": frozenset({0, 5, 7, 10}),
    "6": frozenset({0, 4, 7, 9}),
    "m6": frozenset({0, 3, 7, 9}),
}

_ALL_TEMPLATES: dict[str, tuple[frozenset[int], bool]] = {
    **{k: (v, False) for k, v in _CORE_TEMPLATES.items()},
    **{k: (v, True) for k, v in _TENSION_TEMPLATES.items()},
}


def _cluster_onset_chords(
    notes: list[NoteEvent], onset_window_s: float = 0.045
) -> list[list[NoteEvent]]:
    if not notes:
        return []
    ordered = sorted(notes, key=lambda n: (n.start, n.pitch))
    clusters: list[list[NoteEvent]] = [[ordered[0]]]
    anchor = ordered[0].start
    for note in ordered[1:]:
        if abs(note.start - anchor) <= onset_window_s:
            clusters[-1].append(note)
        else:
            clusters.append([note])
            anchor = note.start
    return clusters


def _cluster_matches_exact_template(
    by_pitch: list[NoteEvent],
    weak_vel_thresh: int,
    tension_keep_vel: int,
) -> bool:
    """Return True if all notes cleanly fit a guitar chord voicing (and any tension has sufficient velocity)."""
    rel_pcs_all = {n.pitch % 12 for n in by_pitch}
    if len(rel_pcs_all) < 2:
        return True

    bass_pc = by_pitch[0].pitch % 12
    all_confident = all(n.velocity >= weak_vel_thresh for n in by_pitch)
    for name, (tpl, is_tension) in _ALL_TEMPLATES.items():
        candidate_roots = [bass_pc] + sorted(rel_pcs_all - {bass_pc})
        for root_pc in candidate_roots:
            shifted = {(p - root_pc) % 12 for p in rel_pcs_all}
            if shifted == tpl:
                exact_match = True
            elif all_confident and root_pc == bass_pc and shifted.issubset(tpl):
                exact_match = True
            else:
                exact_match = False
            if not exact_match:
                continue
            if not is_tension:
                return True
            core_only = frozenset({0, 3, 4, 7})
            tension_notes = [
                n for n in by_pitch if ((n.pitch % 12 - root_pc) % 12) not in core_only
            ]
            if tension_notes and all(
                n.velocity >= min(weak_vel_thresh, tension_keep_vel)
                for n in tension_notes
            ):
                return True
    return False


def _best_template_pcs(by_pitch: list[NoteEvent]) -> frozenset[int]:
    """Score all (root, template) candidates weighted by note velocity and return absolute pitch classes."""
    bass_pc = by_pitch[0].pitch % 12
    present_pcs = {n.pitch % 12 for n in by_pitch}
    candidate_roots = sorted(present_pcs)

    best_score = -1e9
    best_abs_pcs: frozenset[int] = frozenset()

    for root_pc in candidate_roots:
        for name, (tpl, is_tension) in _ALL_TEMPLATES.items():
            abs_pcs = frozenset((root_pc + iv) % 12 for iv in tpl)
            matched_pcs = present_pcs & abs_pcs
            if name == "dim" and len(matched_pcs) < 3:
                continue
            matched_vel = sum(n.velocity for n in by_pitch if (n.pitch % 12) in abs_pcs)
            unmatched_vel = sum(n.velocity for n in by_pitch if (n.pitch % 12) not in abs_pcs)
            missing_cnt = len(abs_pcs - present_pcs)
            score = float(matched_vel) - 1.35 * float(unmatched_vel) - 35.0 * float(missing_cnt)
            if root_pc == bass_pc:
                score += 65.0
            if not is_tension:
                score += 12.0
            score -= 2.0 * len(tpl)
            if score > best_score:
                best_score = score
                best_abs_pcs = abs_pcs

    return best_abs_pcs


def rescore_guitar_chords(
    notes: list[NoteEvent],
    onset_window_s: float = 0.045,
    weak_vel_thresh: int = 62,
    tension_keep_vel: int = 68,
) -> tuple[list[NoteEvent], dict[str, int]]:
    """Rescore borderline notes in guitar chord clusters using standard voicing priors.

    - Leaves intentional tensions (maj7, dom7, min7, sus4, sus2, add9, etc.) untouched
      whenever their velocity is sufficient.
    - Snaps borderline (±1st, velocity < weak_vel_thresh) off-template bleed notes to the
      closest in-template voicing pitch, or removes adjacent-fret bleed duplicates.
    """
    if not notes:
        return [], {"corrected": 0, "removed": 0}

    corrected = 0
    removed = 0
    out: list[NoteEvent] = []

    for cluster in _cluster_onset_chords(notes, onset_window_s=onset_window_s):
        by_pitch = sorted(cluster, key=lambda n: n.pitch)
        if len(by_pitch) < 2 or len(by_pitch) > 8:
            out.extend(by_pitch)
            continue

        if _cluster_matches_exact_template(by_pitch, weak_vel_thresh, tension_keep_vel):
            out.extend(by_pitch)
            continue

        target_pcs = _best_template_pcs(by_pitch)
        if not target_pcs:
            out.extend(by_pitch)
            continue

        existing_pitches = {n.pitch for n in by_pitch}
        for note in by_pitch:
            pc = note.pitch % 12
            if pc in target_pcs or note.velocity >= weak_vel_thresh:
                out.append(note)
                continue

            # Borderline off-chord note (< weak_vel_thresh): snap ±1 semitone or remove bleed
            down_p = note.pitch - 1
            up_p = note.pitch + 1
            down_in = down_p >= 40 and (down_p % 12) in target_pcs
            up_in = up_p <= 88 and (up_p % 12) in target_pcs

            # If ±1 target already exists in the chord (adjacent fret bleed) or too faint, remove
            if (down_in and down_p in existing_pitches) or (
                up_in and up_p in existing_pitches
            ):
                removed += 1
                continue

            chosen_pitch: int | None = None
            if down_in and not up_in:
                chosen_pitch = down_p
            elif up_in and not down_in:
                chosen_pitch = up_p
            elif down_in and up_in:
                chosen_pitch = down_p

            if chosen_pitch is not None and note.velocity >= 42:
                corrected += 1
                existing_pitches.add(chosen_pitch)
                out.append(
                    NoteEvent(
                        pitch=chosen_pitch,
                        start=note.start,
                        end=note.end,
                        velocity=note.velocity,
                        pan_score=note.pan_score,
                    )
                )
            else:
                removed += 1

    out.sort(key=lambda n: (n.start, n.pitch))
    return out, {"corrected": corrected, "removed": removed}
