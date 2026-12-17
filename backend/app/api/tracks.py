from __future__ import annotations

import json
from typing import Any, cast

from fastapi import APIRouter, HTTPException, Request, status

from app.schemas import (
    MidiCleanOptions,
    MidiTrackName,
    TrackAnalysisPatchRequest,
    TrackAnalysisPatchResponse,
)
from app.services.cache import CacheManager
from app.services.job_manager import JobManager
from app.services.library_service import _resolve_latest_midi_result, _resolve_separation_result
from app.services.midi.cleaner import NO_DEFAULT_KEY_SNAP_TRACKS, clean_notes
from app.services.midi.exporter import (
    CANONICAL_TRACK_ORDER,
    GM_PROGRAMS,
    write_multitrack_midi,
    write_notes_json,
    write_single_track_midi,
)
from app.services.midi.types import NoteEvent

router = APIRouter(prefix="/api/tracks", tags=["tracks"])

_VALID_TONICS = {"C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"}


@router.patch("/{sha256}/analysis", response_model=TrackAnalysisPatchResponse)
def patch_track_analysis(
    request: Request,
    sha256: str,
    body: TrackAnalysisPatchRequest,
) -> TrackAnalysisPatchResponse:
    cache: CacheManager = request.app.state.cache
    job_manager: JobManager = request.app.state.job_manager

    tonic = body.key_tonic.strip().upper()
    if tonic not in _VALID_TONICS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported key tonic: {body.key_tonic!r}",
        )

    if cache.get_upload(sha256) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Track '{sha256}' not found",
        )

    new_bpm = round(float(body.bpm), 1)
    new_key_label = f"{tonic} {body.key_mode}"

    sep_res, sep_engine, _ = _resolve_separation_result(cache, sha256)
    updated_beats: list[float] = []
    updated_offset = 0.0

    if sep_res is not None and sep_engine is not None:
        old_bpm = float(sep_res.get("bpm") or new_bpm)
        raw_beats = [float(b) for b in (sep_res.get("beat_times") or [])]
        raw_offset = float(sep_res.get("downbeat_offset") or 0.0)
        updated_offset = round(raw_offset, 4)
        if raw_beats and old_bpm > 0.0 and new_bpm > 0.0:
            ratio = new_bpm / old_bpm
            if abs(ratio - 1.0) <= 0.01:
                updated_beats = raw_beats
            elif abs(ratio - 2.0) <= 0.08:
                subdivided: list[float] = []
                for idx, beat in enumerate(raw_beats):
                    subdivided.append(round(beat, 4))
                    if idx + 1 < len(raw_beats):
                        subdivided.append(
                            round((beat + raw_beats[idx + 1]) * 0.5, 4)
                        )
                if len(raw_beats) >= 2:
                    intervals = [
                        raw_beats[i + 1] - raw_beats[i]
                        for i in range(len(raw_beats) - 1)
                    ]
                    intervals.sort()
                    med_interval = intervals[len(intervals) // 2]
                    subdivided.append(
                        round(raw_beats[-1] + 0.5 * med_interval, 4)
                    )
                updated_beats = subdivided
            elif abs(ratio - 0.5) <= 0.04:
                updated_beats = [round(b, 4) for b in raw_beats[::2]]
            else:
                updated_beats = []
        else:
            updated_beats = raw_beats

        updated_sep = {
            **sep_res,
            "bpm": new_bpm,
            "key_tonic": tonic,
            "key_mode": body.key_mode,
            "key_label": new_key_label,
            "beat_times": updated_beats,
            "downbeat_offset": updated_offset,
        }
        cache.save_job_result(sha256, f"separate_stems__{sep_engine}", updated_sep)
        for rec in job_manager.list_jobs():
            if (
                rec.sha256 == sha256
                and rec.job_type == "separate_stems"
                and rec.status == "succeeded"
                and (rec.result or {}).get("engine") == sep_engine
            ):
                job_manager.update_job_result(rec.job_id, updated_sep)

    midi_requantized = False
    midi_job_id: str | None = None

    if body.requantize_midi:
        midi_res, _ = _resolve_latest_midi_result(cache, sha256)
        if midi_res is not None:
            options_hash = str(midi_res.get("options_hash") or "")
            notes_path = cache.get_midi_notes_json_path(sha256, options_hash)
            if options_hash and notes_path.exists():
                payload = json.loads(notes_path.read_text(encoding="utf-8"))
                midi_opts = MidiCleanOptions.model_validate(
                    payload.get("options") or midi_res.get("options") or {}
                )
                midi_dir = cache.get_midi_dir(sha256, options_hash)
                raw_tracks: dict[str, list[dict[str, Any]]] = dict(
                    payload.get("tracks") or {}
                )
                cleaned_tracks: dict[MidiTrackName, list[NoteEvent]] = {}
                prev_summaries = {
                    item["track"]: dict(item)
                    for item in (midi_res.get("tracks") or [])
                }
                updated_summaries: list[dict[str, Any]] = []

                for tr_name in CANONICAL_TRACK_ORDER:
                    if tr_name not in raw_tracks:
                        continue
                    t_key = cast(MidiTrackName, tr_name)
                    note_objs = [
                        NoteEvent(
                            pitch=int(n["pitch"]),
                            start=float(n["start"]),
                            end=float(n["end"]),
                            velocity=int(n.get("velocity", 90)),
                            pan_score=float(n.get("pan_score", 0.0)),
                        )
                        for n in raw_tracks[tr_name]
                    ]
                    is_drum = t_key == "drums"
                    if is_drum:
                        effective_key_snap = False
                    elif t_key in NO_DEFAULT_KEY_SNAP_TRACKS:
                        effective_key_snap = midi_opts.key_snap_guitar_bass
                    else:
                        effective_key_snap = midi_opts.key_snap

                    cleaned, stats = clean_notes(
                        notes=note_objs,
                        bpm=new_bpm,
                        key_tonic=tonic,
                        key_mode=body.key_mode,
                        ghost_note_cut=midi_opts.ghost_note_cut,
                        ghost_note_min_ms=midi_opts.ghost_note_min_ms,
                        quantize=midi_opts.quantize,
                        key_snap=effective_key_snap,
                        is_drum=is_drum,
                        track_name=t_key,
                        beat_times=updated_beats,
                        downbeat_offset=updated_offset,
                    )
                    cleaned_tracks[t_key] = cleaned
                    write_single_track_midi(
                        notes=cleaned,
                        track_name=t_key,
                        bpm=new_bpm,
                        output_path=midi_dir / f"{t_key}.mid",
                    )

                    program, _, _ = GM_PROGRAMS[t_key]
                    base_summary = prev_summaries.get(t_key, {})
                    updated_summaries.append(
                        {
                            **base_summary,
                            "track": t_key,
                            "program": program,
                            "is_drum": is_drum,
                            "note_count": len(cleaned),
                            "raw_note_count": base_summary.get(
                                "raw_note_count", stats.raw_note_count
                            ),
                            "removed_ghost_notes": stats.removed_ghost_notes,
                            "snapped_key_notes": stats.snapped_key_notes,
                            "download_url": (
                                f"/api/midi/{sha256}/download/{t_key}?options_hash={options_hash}"
                            ),
                        }
                    )

                write_multitrack_midi(
                    tracks_notes=cleaned_tracks,
                    bpm=new_bpm,
                    output_path=cache.get_midi_multitrack_path(sha256, options_hash),
                )
                metadata_summary = {
                    **{k: v for k, v in payload.items() if k != "tracks"},
                    "bpm": new_bpm,
                    "key_tonic": tonic,
                    "key_mode": body.key_mode,
                    "key_label": new_key_label,
                }
                write_notes_json(
                    tracks_notes=cleaned_tracks,
                    metadata_summary=metadata_summary,
                    output_path=notes_path,
                )

                updated_midi_res = {
                    **midi_res,
                    "bpm": new_bpm,
                    "key_tonic": tonic,
                    "key_mode": body.key_mode,
                    "key_label": new_key_label,
                    "tracks": updated_summaries,
                }
                cache.save_job_result(
                    sha256, f"transcribe_midi__{options_hash}", updated_midi_res
                )
                for rec in job_manager.list_jobs():
                    if (
                        rec.sha256 == sha256
                        and rec.job_type == "transcribe_midi"
                        and rec.status == "succeeded"
                        and (rec.result or {}).get("options_hash") == options_hash
                    ):
                        job_manager.update_job_result(rec.job_id, updated_midi_res)
                        midi_job_id = rec.job_id
                midi_requantized = True

    return TrackAnalysisPatchResponse(
        sha256=sha256,
        bpm=new_bpm,
        key_tonic=tonic,
        key_mode=body.key_mode,
        key_label=new_key_label,
        midi_requantized=midi_requantized,
        midi_job_id=midi_job_id,
    )
