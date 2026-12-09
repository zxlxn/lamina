from __future__ import annotations

import gc
import subprocess
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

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

    cmd = [
        ffmpeg_bin,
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
    proc = subprocess.run(cmd, capture_output=True, check=False)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg stereo decode failed for LCR analysis: {err}")
    interleaved = np.frombuffer(proc.stdout, dtype=np.float32)
    frames = interleaved.size // 2
    return interleaved[: frames * 2].reshape(frames, 2).copy(), 44100


def analyze_stereo_lcr(
    audio_path: Path,
    notes: list[NoteEvent],
    ffmpeg_bin: str = "ffmpeg",
) -> tuple[list[NoteEvent], dict[str, float]]:
    """Analyze Left/Center/Right energy in guitar.wav and attach pan_score per note."""
    stereo: np.ndarray | None = None
    try:
        stereo, sr = _load_stereo_audio(audio_path, ffmpeg_bin=ffmpeg_bin)
        if stereo.size == 0:
            return notes, {"left": 0.0, "center": 0.0, "right": 0.0}

        left = stereo[:, 0]
        right = stereo[:, 1]
        mid = 0.5 * (left + right)
        side = 0.5 * (left - right)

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
        eps = 1e-8
        for note in notes:
            s_idx = max(0, int(note.start * sr))
            e_idx = min(stereo.shape[0], max(s_idx + 1, int(note.end * sr)))
            l_seg = left[s_idx:e_idx]
            r_seg = right[s_idx:e_idx]
            m_seg = mid[s_idx:e_idx]
            s_seg = side[s_idx:e_idx]

            l_rms = float(np.sqrt(np.mean(l_seg**2)))
            r_rms = float(np.sqrt(np.mean(r_seg**2)))
            m_rms = float(np.sqrt(np.mean(m_seg**2)))
            s_rms = float(np.sqrt(np.mean(s_seg**2)))

            pan = (r_rms - l_rms) / (l_rms + r_rms + eps)
            # Center focus factor keeps pan_score cleanly in [-1, 1]
            _center_focus = m_rms / (m_rms + s_rms + eps)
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


def _cluster_simultaneous(notes: list[NoteEvent]) -> list[list[NoteEvent]]:
    if not notes:
        return []
    ordered = sorted(notes, key=lambda n: (n.start, n.pitch))
    clusters: list[list[NoteEvent]] = [[ordered[0]]]
    cluster_max_end = ordered[0].end
    cluster_start = ordered[0].start

    for note in ordered[1:]:
        overlap = min(cluster_max_end, note.end) - note.start
        if abs(note.start - cluster_start) <= 0.035 or overlap > 0.025:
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
            if prev.start == note.start:
                # Keep higher skyline voice at identical onset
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


def split_guitar_notes(
    notes: list[NoteEvent],
    audio_path: Path | None = None,
    ffmpeg_bin: str = "ffmpeg",
) -> tuple[list[NoteEvent], list[NoteEvent], dict[str, Any]]:
    """Split guitar notes into Lead (Skyline) & Rhythm via L/C/R panning + 5-fret/6-string rules."""
    lcr_summary = {"left": 0.0, "center": 1.0, "right": 0.0}
    working = list(notes)
    if audio_path is not None and audio_path.exists() and working:
        working, lcr_summary = analyze_stereo_lcr(
            audio_path, working, ffmpeg_bin=ffmpeg_bin
        )

    if not working:
        return [], [], {"collision_clusters": 0, "lcr_energy": lcr_summary}

    clusters = _cluster_simultaneous(working)
    lead_notes: list[NoteEvent] = []
    rhythm_notes: list[NoteEvent] = []
    collision_clusters = 0

    lead_register = 72.0  # C5 baseline
    rhythm_register = 52.0  # E3 baseline

    for cluster in clusters:
        by_pitch = sorted(cluster, key=lambda n: n.pitch)
        if len(by_pitch) == 1:
            single = by_pitch[0]
            dist_lead = abs(single.pitch - lead_register)
            dist_rhythm = abs(single.pitch - rhythm_register)
            # Center-focused panning lightly favors lead when register is ambiguous
            center_bias = (1.0 - abs(single.pan_score)) * 2.0
            if dist_lead - center_bias < dist_rhythm and single.pitch >= 62:
                lead_notes.append(single)
                lead_register = 0.7 * lead_register + 0.3 * single.pitch
            else:
                rhythm_notes.append(single)
                rhythm_register = 0.7 * rhythm_register + 0.3 * single.pitch
            continue

        # Check adjacent fret gaps >= 5 semitones and >6 simultaneous notes
        split_idx: int | None = None
        for idx in range(len(by_pitch) - 1, 0, -1):
            gap = by_pitch[idx].pitch - by_pitch[idx - 1].pitch
            if gap >= 5:
                split_idx = idx
                break

        exceeds_six = len(by_pitch) > 6
        if split_idx is not None or exceeds_six:
            collision_clusters += 1
            if split_idx is not None:
                lower = by_pitch[:split_idx]
                upper = by_pitch[split_idx:]
                lead_segment = _trim_monophonic_overlaps(upper)
                lead_notes.extend(lead_segment)
                if lead_segment:
                    avg_l = sum(n.pitch for n in lead_segment) / len(lead_segment)
                    lead_register = 0.7 * lead_register + 0.3 * avg_l

                rhythm_pool = lower[:6]
                rhythm_notes.extend(rhythm_pool)
                if rhythm_pool:
                    avg_r = sum(n.pitch for n in rhythm_pool) / len(rhythm_pool)
                    rhythm_register = 0.7 * rhythm_register + 0.3 * avg_r
            else:
                # >6 simultaneous notes without 5-fret gap: highest note -> Lead, lower 6 -> Rhythm
                lead_pick = by_pitch[-1]
                rhythm_pool = by_pitch[:-1][:6]
                lead_notes.append(lead_pick)
                rhythm_notes.extend(rhythm_pool)
                lead_register = 0.7 * lead_register + 0.3 * lead_pick.pitch
                avg_r = sum(n.pitch for n in rhythm_pool) / len(rhythm_pool)
                rhythm_register = 0.7 * rhythm_register + 0.3 * avg_r
        else:
            # Playable chord (<=6 notes, compact fret spacing) -> Rhythm
            rhythm_notes.extend(by_pitch)
            avg_r = sum(n.pitch for n in by_pitch) / len(by_pitch)
            rhythm_register = 0.7 * rhythm_register + 0.3 * avg_r

    lead_notes = _trim_monophonic_overlaps(lead_notes)
    rhythm_notes = sorted(rhythm_notes, key=lambda n: (n.start, n.pitch))
    return lead_notes, rhythm_notes, {
        "collision_clusters": collision_clusters,
        "lcr_energy": lcr_summary,
    }
