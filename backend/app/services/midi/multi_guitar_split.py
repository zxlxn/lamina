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
    onset_window_s: float = 0.050,
    overlap_tol_s: float = 0.025,
) -> list[list[NoteEvent]]:
    if not notes:
        return []
    ordered = sorted(notes, key=lambda n: (n.start, n.pitch))
    clusters: list[list[NoteEvent]] = [[ordered[0]]]
    cluster_max_end = ordered[0].end
    cluster_start = ordered[0].start

    for note in ordered[1:]:
        overlap = min(cluster_max_end, note.end) - note.start
        if abs(note.start - cluster_start) <= onset_window_s or overlap > overlap_tol_s:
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


def split_guitar_notes(
    notes: list[NoteEvent],
    audio_path: Path | None = None,
    ffmpeg_bin: str = "ffmpeg",
) -> tuple[list[NoteEvent], list[NoteEvent], dict[str, Any]]:
    """3-priority Guitar 1 (Lead) & Guitar 2 (Rhythm) splitter:
    1. Per-note fundamental-band stereo L/R panning clusters
    2. Center overlap: 50ms simultaneous chords/low rhythm vs high monophonic melody
    3. Fretboard collision resolution (>5 frets or >6 simultaneous voices)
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
        }

    pan_thresh = 0.22
    left_notes = [n for n in working if n.pan_score <= -pan_thresh]
    right_notes = [n for n in working if n.pan_score >= pan_thresh]
    center_notes = [n for n in working if abs(n.pan_score) < pan_thresh]

    lead_notes: list[NoteEvent] = []
    rhythm_notes: list[NoteEvent] = []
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

    # Priority 2: Center overlap / mono separation (50ms chord vs monophonic skyline lead)
    lead_register = (
        sum(n.pitch for n in lead_notes) / len(lead_notes) if lead_notes else 72.0
    )
    rhythm_register = (
        sum(n.pitch for n in rhythm_notes) / len(rhythm_notes)
        if rhythm_notes
        else 52.0
    )

    for cluster in _cluster_simultaneous(remaining_for_center, onset_window_s=0.050):
        by_pitch = sorted(cluster, key=lambda n: n.pitch)
        if len(by_pitch) == 1:
            single = by_pitch[0]
            dist_lead = abs(single.pitch - lead_register)
            dist_rhythm = abs(single.pitch - rhythm_register)
            if single.pitch >= 62 and dist_lead <= dist_rhythm + 2.0:
                lead_notes.append(single)
                lead_register = 0.7 * lead_register + 0.3 * single.pitch
            else:
                rhythm_notes.append(single)
                rhythm_register = 0.7 * rhythm_register + 0.3 * single.pitch
            continue

        # Keep playable chords/power-chords (gap <= 9 st, <= 6 strings) whole in Second Guitar;
        # only split when a wide gap (> 9 st) separates bass chord accompaniment from an upper solo line.
        split_idx: int | None = None
        for idx in range(len(by_pitch) - 1, 0, -1):
            if by_pitch[idx].pitch - by_pitch[idx - 1].pitch > 9:
                split_idx = idx
                break

        exceeds_six = len(by_pitch) > 6
        if split_idx is not None:
            collision_clusters += 1
            lower = by_pitch[:split_idx]
            upper = by_pitch[split_idx:]
            lead_seg = _trim_monophonic_overlaps(upper)
            lead_notes.extend(lead_seg)
            if lead_seg:
                lead_register = 0.7 * lead_register + 0.3 * (
                    sum(n.pitch for n in lead_seg) / len(lead_seg)
                )
            rhythm_notes.extend(lower[:6])
            if lower:
                rhythm_register = 0.7 * rhythm_register + 0.3 * (
                    sum(n.pitch for n in lower[:6]) / len(lower[:6])
                )
        elif exceeds_six:
            collision_clusters += 1
            lead_pick = by_pitch[-1]
            rhythm_pool = by_pitch[:-1][:6]
            lead_notes.append(lead_pick)
            rhythm_notes.extend(rhythm_pool)
        else:
            # Simultaneous chord within 50ms (<=6 notes, compact spacing) -> Second Guitar (Rhythm)
            rhythm_notes.extend(by_pitch)
            rhythm_register = 0.7 * rhythm_register + 0.3 * (
                sum(n.pitch for n in by_pitch) / len(by_pitch)
            )

    # Priority 3: Post-pass musical role rebalance & fretboard playability enforcement
    final_lead, final_rhythm, post_collisions = rebalance_guitar_roles(
        lead_notes, rhythm_notes
    )
    collision_clusters += post_collisions

    return final_lead, final_rhythm, {
        "collision_clusters": collision_clusters,
        "lcr_energy": lcr_summary,
        "split_strategy": split_strategy,
        "lead_side": lead_side,
    }
