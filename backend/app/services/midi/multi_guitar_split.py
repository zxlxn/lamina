from __future__ import annotations

import gc
import subprocess
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from app.config import resolve_ffmpeg_bin, subprocess_hidden_kwargs
from app.services.midi.types import NoteEvent


def _load_stereo_audio(
    audio_path: Path, ffmpeg_bin: str = "ffmpeg"
) -> tuple[np.ndarray, int]:
    ext = audio_path.suffix.lower()
    if ext in {".wav", ".flac"}:
        data, sr = sf.read(str(audio_path), dtype="float32", always_2d=True)
        if data.shape[1] == 1:
            data = np.repeat(data, 2, axis=1)
        return data[:, :2], int(sr)

    resolved_ffmpeg = resolve_ffmpeg_bin(ffmpeg_bin)
    cmd = [
        resolved_ffmpeg,
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(audio_path),
        "-ac",
        "2",
        "-ar",
        "44100",
        "-f",
        "f32le",
        "pipe:1",
    ]
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=60,
            check=False,
            **subprocess_hidden_kwargs(),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("ffmpeg stereo decode timed out for LCR analysis") from exc
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg stereo decode failed for LCR analysis: {err}")
    interleaved = np.frombuffer(proc.stdout, dtype=np.float32)
    frames = interleaved.size // 2
    return interleaved[: frames * 2].reshape(frames, 2).copy(), 44100


def analyze_note_band_stereo_pan(
    audio_path: Path,
    notes: list[NoteEvent],
    ffmpeg_bin: str = "ffmpeg",
) -> tuple[list[NoteEvent], dict[str, float]]:
    """Compute per-note stereo L/R energy at each note's fundamental frequency band."""
    stereo: np.ndarray | None = None
    try:
        stereo, sr = _load_stereo_audio(audio_path, ffmpeg_bin=ffmpeg_bin)
        if stereo.size == 0:
            return notes, {"left": 0.0, "center": 0.0, "right": 0.0}

        left = stereo[:, 0]
        right = stereo[:, 1]
        mid = 0.5 * (left + right)

        l_only = float(np.sqrt(np.mean(np.maximum(0.0, left**2 - 0.5 * mid**2))))
        c_energy = float(np.sqrt(np.mean(mid**2)))
        r_only = float(np.sqrt(np.mean(np.maximum(0.0, right**2 - 0.5 * mid**2))))
        total = l_only + c_energy + r_only + 1e-8
        lcr_summary = {
            "left": round(l_only / total, 4),
            "center": round(c_energy / total, 4),
            "right": round(r_only / total, 4),
        }

        enriched: list[NoteEvent] = []
        eps = 1e-10
        for note in notes:
            s_idx = max(0, int(note.start * sr))
            e_idx = min(stereo.shape[0], max(s_idx + 128, int(note.end * sr)))
            l_seg = left[s_idx:e_idx]
            r_seg = right[s_idx:e_idx]

            n_fft = 1
            seg_len = max(256, len(l_seg))
            while n_fft < seg_len:
                n_fft <<= 1
            n_fft = max(4096, min(32768, n_fft))

            win = np.hanning(len(l_seg)) if len(l_seg) > 1 else np.ones(1, dtype=np.float32)
            l_spec = np.abs(np.fft.rfft(l_seg * win, n=n_fft)) ** 2
            r_spec = np.abs(np.fft.rfft(r_seg * win, n=n_fft)) ** 2
            freqs = np.fft.rfftfreq(n_fft, d=1.0 / sr)

            f0 = 440.0 * (2.0 ** ((note.pitch - 69) / 12.0))
            f0_mask = (freqs >= 0.85 * f0) & (freqs <= 1.18 * f0)
            h2_mask = (freqs >= 1.75 * f0) & (freqs <= 2.25 * f0)

            e_l = float(np.sum(l_spec[f0_mask])) + 0.25 * float(np.sum(l_spec[h2_mask]))
            e_r = float(np.sum(r_spec[f0_mask])) + 0.25 * float(np.sum(r_spec[h2_mask]))

            if e_l + e_r <= 1e-9:
                e_l = float(np.mean(l_seg**2))
                e_r = float(np.mean(r_seg**2))

            pan = (e_r - e_l) / (e_l + e_r + eps)
            enriched.append(
                NoteEvent(
                    pitch=note.pitch,
                    start=note.start,
                    end=note.end,
                    velocity=note.velocity,
                    pan_score=round(max(-1.0, min(1.0, pan)), 4),
                )
            )
        return enriched, lcr_summary
    finally:
        del stereo
        gc.collect()


def analyze_stereo_lcr(
    audio_path: Path,
    notes: list[NoteEvent],
    ffmpeg_bin: str = "ffmpeg",
) -> tuple[list[NoteEvent], dict[str, float]]:
    """Backward-compatible alias for per-note fundamental-band stereo L/C/R analysis."""
    return analyze_note_band_stereo_pan(audio_path, notes, ffmpeg_bin=ffmpeg_bin)


def _cluster_simultaneous(
    notes: list[NoteEvent],
    onset_window_s: float = 0.045,
    overlap_tol_s: float = 0.025,
) -> list[list[NoteEvent]]:
    """Cluster simultaneous notes (strictly by 45ms onset window when overlap_tol_s<=0)."""
    if not notes:
        return []
    ordered = sorted(notes, key=lambda n: (n.start, n.pitch))
    clusters: list[list[NoteEvent]] = [[ordered[0]]]
    cluster_max_end = ordered[0].end
    cluster_start = ordered[0].start

    for note in ordered[1:]:
        overlap = min(cluster_max_end, note.end) - note.start
        within_onset = abs(note.start - cluster_start) <= onset_window_s
        within_overlap = overlap_tol_s > 0 and overlap > overlap_tol_s
        if within_onset or within_overlap:
            clusters[-1].append(note)
            cluster_max_end = max(cluster_max_end, note.end)
        else:
            clusters.append([note])
            cluster_start = note.start
            cluster_max_end = note.end
    return clusters


def _trim_monophonic_overlaps(notes: list[NoteEvent]) -> list[NoteEvent]:
    ordered = sorted(notes, key=lambda n: (n.start, -n.pitch))
    trimmed: list[NoteEvent] = []
    for note in ordered:
        if trimmed:
            prev = trimmed[-1]
            if abs(prev.start - note.start) <= 1e-4:
                continue
            if prev.end > note.start:
                prev.end = max(prev.start + 0.03, note.start)
        trimmed.append(
            NoteEvent(
                pitch=note.pitch,
                start=note.start,
                end=note.end,
                velocity=note.velocity,
                pan_score=note.pan_score,
            )
        )
    return trimmed


def _chord_density(notes: list[NoteEvent]) -> float:
    if not notes:
        return 0.0
    clusters = _cluster_simultaneous(notes, onset_window_s=0.050)
    multi = sum(1 for c in clusters if len(c) >= 2)
    return multi / max(1, len(clusters))


def _is_intact_chord_cluster(by_pitch: list[NoteEvent]) -> bool:
    """Return True if a simultaneous cluster represents a playable single-guitar chord or power chord."""
    if len(by_pitch) < 2 or len(by_pitch) > 6:
        return False
    if by_pitch[-1].pitch - by_pitch[0].pitch > 24:
        return False
    max_adj_gap = max(
        by_pitch[idx].pitch - by_pitch[idx - 1].pitch for idx in range(1, len(by_pitch))
    )
    return max_adj_gap <= 9


def rebalance_guitar_roles(
    lead_notes: list[NoteEvent],
    rhythm_notes: list[NoteEvent],
) -> tuple[list[NoteEvent], list[NoteEvent], int]:
    """Ensure chords/power-chords stay intact on Second Guitar and solo melodies route to First Guitar."""
    rebalanced_lead: list[NoteEvent] = []
    rebalanced_rhythm: list[NoteEvent] = []

    for cluster in _cluster_simultaneous(lead_notes, onset_window_s=0.050):
        by_pitch = sorted(cluster, key=lambda n: n.pitch)
        if _is_intact_chord_cluster(by_pitch):
            mean_pitch = sum(n.pitch for n in by_pitch) / len(by_pitch)
            if len(by_pitch) >= 3 or mean_pitch <= 66.0:
                rebalanced_rhythm.extend(by_pitch)
                continue
        rebalanced_lead.extend(by_pitch)

    for cluster in _cluster_simultaneous(rhythm_notes, onset_window_s=0.050):
        by_pitch = sorted(cluster, key=lambda n: n.pitch)
        if len(by_pitch) == 1 and by_pitch[0].pitch >= 67:
            single = by_pitch[0]
            has_lead_overlap = any(
                abs(ln.start - single.start) <= 0.040
                or (min(ln.end, single.end) - max(ln.start, single.start)) > 0.025
                for ln in rebalanced_lead
            )
            if not has_lead_overlap:
                rebalanced_lead.append(single)
                continue
        rebalanced_rhythm.extend(by_pitch)

    return _enforce_fretboard_playability(rebalanced_lead, rebalanced_rhythm)


def _enforce_fretboard_playability(
    lead_notes: list[NoteEvent],
    rhythm_notes: list[NoteEvent],
) -> tuple[list[NoteEvent], list[NoteEvent], int]:
    """Priority 3: ensure <=6 simultaneous strings & no >5-fret stretch collision."""
    collisions = 0
    cleaned_rhythm: list[NoteEvent] = []
    extra_lead: list[NoteEvent] = list(lead_notes)

    for cluster in _cluster_simultaneous(rhythm_notes, onset_window_s=0.050):
        by_pitch = sorted(cluster, key=lambda n: n.pitch)
        if len(by_pitch) <= 1:
            cleaned_rhythm.extend(by_pitch)
            continue

        split_idx: int | None = None
        for idx in range(len(by_pitch) - 1, 0, -1):
            gap = by_pitch[idx].pitch - by_pitch[idx - 1].pitch
            # Adjacent string spacing is 4-5 semitones, so >9 semitones (~>5 frets reach)
            # between adjacent cluster notes cannot be fretted on one guitar.
            if gap > 9:
                split_idx = idx
                break

        if split_idx is not None:
            collisions += 1
            cleaned_rhythm.extend(by_pitch[:split_idx][:6])
            extra_lead.extend(by_pitch[split_idx:])
        elif len(by_pitch) > 6:
            collisions += 1
            cleaned_rhythm.extend(by_pitch[:6])
            extra_lead.extend(by_pitch[6:])
        else:
            cleaned_rhythm.extend(by_pitch)

    final_lead = _trim_monophonic_overlaps(extra_lead)
    final_rhythm = sorted(cleaned_rhythm, key=lambda n: (n.start, n.pitch))
    return final_lead, final_rhythm, collisions


def _smooth_bars_hysteresis(
    lead_notes: list[NoteEvent],
    rhythm_notes: list[NoteEvent],
    bar_dur: float,
    locked_chord_keys: set[tuple[int, int]],
) -> tuple[list[NoteEvent], list[NoteEvent], float]:
    """Smooth single-bar monophonic flickers (>=2 consecutive bars hysteresis) and compute coexistence_ratio."""
    all_bars: set[int] = set()
    lead_by_bar: dict[int, list[NoteEvent]] = {}
    rhythm_by_bar: dict[int, list[NoteEvent]] = {}

    for n in lead_notes:
        b = max(0, int(n.start / bar_dur))
        all_bars.add(b)
        lead_by_bar.setdefault(b, []).append(n)
    for n in rhythm_notes:
        b = max(0, int(n.start / bar_dur))
        all_bars.add(b)
        rhythm_by_bar.setdefault(b, []).append(n)

    if not all_bars:
        return lead_notes, rhythm_notes, 0.0

    max_bar = max(all_bars)
    # Assign primary role for each active bar ("both", "lead", "rhythm")
    states: dict[int, str] = {}
    for b in sorted(all_bars):
        has_l = bool(lead_by_bar.get(b))
        has_r = bool(rhythm_by_bar.get(b))
        if has_l and has_r:
            states[b] = "both"
        elif has_l:
            states[b] = "lead"
        else:
            states[b] = "rhythm"

    # Hysteresis: eliminate 1-bar monophonic flickers (X -> Y -> X becomes X -> X -> X)
    for b in range(1, max_bar):
        prev_s = states.get(b - 1)
        cur_s = states.get(b)
        next_s = states.get(b + 1)
        if not prev_s or not cur_s or not next_s:
            continue
        if prev_s == next_s and cur_s != prev_s and cur_s in ("lead", "rhythm") and prev_s in ("lead", "rhythm"):
            if prev_s == "rhythm" and lead_by_bar.get(b):
                rhythm_by_bar.setdefault(b, []).extend(lead_by_bar[b])
                lead_by_bar[b] = []
                states[b] = "rhythm"
            elif prev_s == "lead" and rhythm_by_bar.get(b):
                movable = [
                    n
                    for n in rhythm_by_bar[b]
                    if (int(round(n.start * 1000)), n.pitch) not in locked_chord_keys
                ]
                if len(movable) == len(rhythm_by_bar[b]):
                    lead_by_bar.setdefault(b, []).extend(movable)
                    rhythm_by_bar[b] = []
                    states[b] = "lead"

    final_lead: list[NoteEvent] = []
    final_rhythm: list[NoteEvent] = []
    coexist_count = 0
    for b in sorted(all_bars):
        bl = lead_by_bar.get(b) or []
        br = rhythm_by_bar.get(b) or []
        final_lead.extend(bl)
        final_rhythm.extend(br)
        if bl and br:
            coexist_count += 1

    coexistence_ratio = coexist_count / max(1, len(all_bars))
    return final_lead, final_rhythm, round(coexistence_ratio, 4)


def split_guitar_notes(
    notes: list[NoteEvent],
    audio_path: Path | None = None,
    ffmpeg_bin: str = "ffmpeg",
    bpm: float = 120.0,
) -> tuple[list[NoteEvent], list[NoteEvent], dict[str, Any]]:
    """Layer-2 Guitar 1 (Lead) & Guitar 2 (Rhythm) splitter:
    1. Per-note fundamental-band stereo L/R panning clusters
    2. 45ms Atomic Chord Units kept whole in Second Guitar + upper sustaining solos (>35ms, >=+5st) -> First Guitar
    3. Bar-level 2-bar hysteresis smoothing & coexistence_ratio check (>=0.10)
    4. Fretboard collision resolution (>5 frets or >6 simultaneous voices)
    """
    lcr_summary = {"left": 0.0, "center": 1.0, "right": 0.0}
    working = list(notes)
    if audio_path is not None and audio_path.exists() and working:
        working, lcr_summary = analyze_note_band_stereo_pan(
            audio_path, working, ffmpeg_bin=ffmpeg_bin
        )

    if not working:
        return [], [], {
            "collision_clusters": 0,
            "lcr_energy": lcr_summary,
            "split_strategy": "empty",
            "lead_side": None,
            "coexistence_ratio": 0.0,
            "is_dual_confirmed": False,
        }

    pan_thresh = 0.22
    left_notes = [n for n in working if n.pan_score <= -pan_thresh]
    right_notes = [n for n in working if n.pan_score >= pan_thresh]
    center_notes = [n for n in working if abs(n.pan_score) < pan_thresh]

    lead_notes: list[NoteEvent] = []
    rhythm_notes: list[NoteEvent] = []
    locked_chord_keys: set[tuple[int, int]] = set()
    collision_clusters = 0
    split_strategy = "center_chord_vs_lead"
    lead_side: str | None = None

    # Priority 1: Distinct Left and Right stereo clusters
    if left_notes and right_notes:
        split_strategy = "stereo_pan_primary"
        left_mean_pitch = sum(n.pitch for n in left_notes) / len(left_notes)
        right_mean_pitch = sum(n.pitch for n in right_notes) / len(right_notes)
        left_score = left_mean_pitch - 8.0 * _chord_density(left_notes)
        right_score = right_mean_pitch - 8.0 * _chord_density(right_notes)

        if right_score >= left_score:
            lead_side = "right"
            lead_notes.extend(right_notes)
            rhythm_notes.extend(left_notes)
        else:
            lead_side = "left"
            lead_notes.extend(left_notes)
            rhythm_notes.extend(right_notes)
        remaining_for_center = center_notes
    else:
        remaining_for_center = working

    # Priority 2: Layer-2 45ms Atomic Chord Units vs sustaining upper solo
    onset_units = _cluster_simultaneous(
        remaining_for_center, onset_window_s=0.045, overlap_tol_s=0.0
    )
    active_chord_spans: list[tuple[float, float, int]] = []
    monophonic_candidates: list[NoteEvent] = []

    for unit in onset_units:
        by_pitch = sorted(unit, key=lambda n: n.pitch)
        if len(by_pitch) == 1:
            monophonic_candidates.append(by_pitch[0])
            continue

        split_idx: int | None = None
        for idx in range(len(by_pitch) - 1, 0, -1):
            if by_pitch[idx].pitch - by_pitch[idx - 1].pitch > 9:
                split_idx = idx
                break

        if split_idx is not None:
            collision_clusters += 1
            lower = by_pitch[:split_idx][:6]
            upper = by_pitch[split_idx:]
            rhythm_notes.extend(lower)
            for ln in lower:
                locked_chord_keys.add((int(round(ln.start * 1000)), ln.pitch))
            if lower:
                active_chord_spans.append(
                    (
                        min(n.start for n in lower),
                        max(n.end for n in lower),
                        max(n.pitch for n in lower),
                    )
                )
            lead_notes.extend(_trim_monophonic_overlaps(upper))
        elif len(by_pitch) > 6:
            collision_clusters += 1
            lower = by_pitch[:6]
            rhythm_notes.extend(lower)
            for ln in lower:
                locked_chord_keys.add((int(round(ln.start * 1000)), ln.pitch))
            active_chord_spans.append(
                (
                    min(n.start for n in lower),
                    max(n.end for n in lower),
                    max(n.pitch for n in lower),
                )
            )
            lead_notes.extend(by_pitch[6:])
        else:
            # 45ms Atomic Chord Unit (2..6 voices, playable stretch): never split!
            rhythm_notes.extend(by_pitch)
            for cn in by_pitch:
                locked_chord_keys.add((int(round(cn.start * 1000)), cn.pitch))
            active_chord_spans.append(
                (
                    min(n.start for n in by_pitch),
                    max(n.end for n in by_pitch),
                    max(n.pitch for n in by_pitch),
                )
            )

    lead_register = (
        sum(n.pitch for n in lead_notes) / len(lead_notes) if lead_notes else 72.0
    )
    rhythm_register = (
        sum(n.pitch for n in rhythm_notes) / len(rhythm_notes)
        if rhythm_notes
        else 52.0
    )

    for single in monophonic_candidates:
        # Sustaining chord upper solo check: >= chord_top + 5st & independent attack (>35ms)
        over_chord_solo = any(
            (single.start - c_start) > 0.035
            and single.start < (c_end - 0.010)
            and single.pitch >= (c_top + 5)
            for c_start, c_end, c_top in active_chord_spans
        )
        if over_chord_solo:
            lead_notes.append(single)
            lead_register = 0.7 * lead_register + 0.3 * single.pitch
            continue

        dist_lead = abs(single.pitch - lead_register)
        dist_rhythm = abs(single.pitch - rhythm_register)
        if single.pitch >= 62 and (bool(lead_notes) and dist_lead <= dist_rhythm + 2.0):
            lead_notes.append(single)
            lead_register = 0.7 * lead_register + 0.3 * single.pitch
        else:
            rhythm_notes.append(single)
            rhythm_register = 0.7 * rhythm_register + 0.3 * single.pitch

    bar_dur = 4.0 * (60.0 / max(40.0, min(240.0, float(bpm))))
    smoothed_lead, smoothed_rhythm, coexistence_ratio = _smooth_bars_hysteresis(
        lead_notes, rhythm_notes, bar_dur=bar_dur, locked_chord_keys=locked_chord_keys
    )

    # Priority 3: Post-pass musical role rebalance & fretboard playability enforcement
    final_lead, final_rhythm, post_collisions = rebalance_guitar_roles(
        smoothed_lead, smoothed_rhythm
    )
    collision_clusters += post_collisions

    # Recompute final coexistence_ratio across bars after playability rebalance
    l_bars = {max(0, int(n.start / bar_dur)) for n in final_lead}
    r_bars = {max(0, int(n.start / bar_dur)) for n in final_rhythm}
    all_b = l_bars | r_bars
    if all_b:
        coexistence_ratio = round(len(l_bars & r_bars) / len(all_b), 4)

    return final_lead, final_rhythm, {
        "collision_clusters": collision_clusters,
        "lcr_energy": lcr_summary,
        "split_strategy": split_strategy,
        "lead_side": lead_side,
        "coexistence_ratio": coexistence_ratio,
        "is_dual_confirmed": coexistence_ratio >= 0.10,
    }
