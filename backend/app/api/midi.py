from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, cast

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request, status
from fastapi.responses import FileResponse

from app.config import Settings
from app.schemas import (
    AlphaTexResponse,
    GuitarTuningOption,
    MidiEngineInfo,
    MidiNotesPatchRequest,
    MidiNotesPatchResponse,
    MidiNotesResponse,
    MidiTrackName,
    NoteEventPayload,
    SeparationEngineId,
)
from app.services.audio_export import build_content_disposition
from app.services.cache import CacheManager
from app.services.job_manager import JobManager
from app.services.midi import list_midi_engines
from app.services.midi.alphatex_builder import build_alphatex
from app.services.midi.exporter import (
    CANONICAL_TRACK_ORDER,
    GM_PROGRAMS,
    build_daw_zip_pack,
    write_multitrack_midi,
    write_notes_json,
    write_single_track_midi,
)
from app.services.midi.types import NoteEvent

router = APIRouter(prefix="/api/midi", tags=["midi"])


def _resolve_base_name(cache: CacheManager, sha256: str) -> str:
    upload = cache.get_upload(sha256)
    if upload is None:
        return "lamina_track"
    stem = Path(upload.filename).stem.strip()
    return stem or "lamina_track"


def _resolve_options_hash(
    cache: CacheManager, sha256: str, options_hash: str | None
) -> str:
    resolved = options_hash or cache.get_latest_midi_hash(sha256)
    if not resolved:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No MIDI transcription found for sha256={sha256}",
        )
    return resolved


def _resolve_midi_job(
    request: Request, job_id: str
) -> tuple[CacheManager, JobManager, dict[str, Any], Path]:
    cache: CacheManager = request.app.state.cache
    job_manager: JobManager = request.app.state.job_manager

    job = job_manager.get_job(job_id)
    if job is None or job.job_type != "transcribe_midi" or job.result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Completed MIDI transcription job not found: {job_id}",
        )
    if job.status != "succeeded":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"MIDI job {job_id} is not succeeded (status={job.status})",
        )

    result = dict(job.result)
    sha256 = str(result.get("sha256") or job.sha256)
    options_hash = str(result.get("options_hash") or "")
    notes_path = cache.get_midi_notes_json_path(sha256, options_hash)
    if not notes_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"notes.json not found for job_id={job_id}",
        )
    return cache, job_manager, result, notes_path


@router.get("/engines", response_model=list[MidiEngineInfo])
def get_midi_engines() -> list[MidiEngineInfo]:
    return list_midi_engines()


@router.get("/{job_id}/notes", response_model=MidiNotesResponse)
def get_midi_notes(request: Request, job_id: str) -> MidiNotesResponse:
    _cache, _jm, result, notes_path = _resolve_midi_job(request, job_id)
    payload = json.loads(notes_path.read_text(encoding="utf-8"))
    raw_tracks = payload.get("tracks") or {}

    parsed_tracks: dict[MidiTrackName, list[NoteEventPayload]] = {}
    for tr_name, tr_notes in raw_tracks.items():
        parsed_tracks[cast(MidiTrackName, tr_name)] = [
            NoteEventPayload.model_validate(n) for n in tr_notes
        ]

    return MidiNotesResponse(
        job_id=job_id,
        sha256=str(payload.get("sha256") or result.get("sha256") or ""),
        options_hash=str(
            payload.get("options_hash") or result.get("options_hash") or ""
        ),
        bpm=float(payload.get("bpm") or result.get("bpm") or 120.0),
        key_label=str(payload.get("key_label") or result.get("key_label") or "C major"),
        tracks=parsed_tracks,
    )


def _dict_to_notes(items: list[dict[str, Any]]) -> list[NoteEvent]:
    return [
        NoteEvent(
            pitch=int(n["pitch"]),
            start=float(n["start"]),
            end=float(n["end"]),
            velocity=int(n.get("velocity", 90)),
            pan_score=float(n.get("pan_score", 0.0)),
        )
        for n in items
    ]


def _merge_guitar_notes(lead: list[NoteEvent], rhythm: list[NoteEvent]) -> list[NoteEvent]:
    """Combine First & Second Guitar tracks into a playable single-guitar score."""
    merged = sorted([*lead, *rhythm], key=lambda n: (n.start, n.pitch))
    deduped: list[NoteEvent] = []
    for n in merged:
        duplicate = False
        for idx in range(len(deduped) - 1, -1, -1):
            prev = deduped[idx]
            if n.start - prev.start > 0.030:
                break
            if prev.pitch == n.pitch:
                if n.velocity > prev.velocity:
                    deduped[idx] = NoteEvent(
                        pitch=prev.pitch,
                        start=min(prev.start, n.start),
                        end=max(prev.end, n.end),
                        velocity=n.velocity,
                        pan_score=0.0,
                    )
                duplicate = True
                break
        if not duplicate:
            deduped.append(
                NoteEvent(
                    pitch=n.pitch,
                    start=n.start,
                    end=n.end,
                    velocity=n.velocity,
                    pan_score=0.0,
                )
            )
    return deduped


@router.get("/{job_id}/alphatex", response_model=AlphaTexResponse)
def get_midi_alphatex(
    request: Request,
    job_id: str,
    track: MidiTrackName = Query(default="guitar_lead"),
    tuning: GuitarTuningOption = Query(default="auto"),
) -> AlphaTexResponse:
    cache, _jm, result, notes_path = _resolve_midi_job(request, job_id)
    payload = json.loads(notes_path.read_text(encoding="utf-8"))
    raw_tracks = payload.get("tracks") or {}

    sha256 = str(payload.get("sha256") or result.get("sha256") or "")
    options_hash = str(
        payload.get("options_hash") or result.get("options_hash") or ""
    )
    bpm = float(payload.get("bpm") or result.get("bpm") or 120.0)
    base_name = _resolve_base_name(cache, sha256)

    if track in raw_tracks:
        notes = _dict_to_notes(raw_tracks[track])
    elif track == "guitar" and (
        "guitar_lead" in raw_tracks or "guitar_rhythm" in raw_tracks
    ):
        lead_list = _dict_to_notes(raw_tracks.get("guitar_lead") or [])
        rhythm_list = _dict_to_notes(raw_tracks.get("guitar_rhythm") or [])
        notes = _merge_guitar_notes(lead_list, rhythm_list)
    elif track in ("guitar_lead", "guitar_rhythm") and "guitar" in raw_tracks:
        from app.services.midi.multi_guitar_split import split_guitar_notes

        single_notes = _dict_to_notes(raw_tracks["guitar"])
        dyn_lead, dyn_rhythm, _meta = split_guitar_notes(
            single_notes, audio_path=None, bpm=bpm
        )
        notes = dyn_lead if track == "guitar_lead" else dyn_rhythm
    else:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Track '{track}' not present in MIDI job {job_id}",
        )

    downbeat_times = [float(d) for d in (payload.get("downbeat_times") or [])]

    built = build_alphatex(
        notes=notes,
        track_name=track,
        bpm=bpm,
        title=base_name,
        tuning_id=tuning,
        downbeat_times=downbeat_times or None,
    )
    return AlphaTexResponse(
        job_id=job_id,
        sha256=sha256,
        options_hash=options_hash,
        **built,
    )


@router.patch("/{job_id}/notes", response_model=MidiNotesPatchResponse)
def patch_midi_notes(
    request: Request,
    job_id: str,
    body: MidiNotesPatchRequest,
) -> MidiNotesPatchResponse:
    cache, job_manager, result, notes_path = _resolve_midi_job(request, job_id)
    payload = json.loads(notes_path.read_text(encoding="utf-8"))

    sha256 = str(payload.get("sha256") or result.get("sha256") or "")
    options_hash = str(
        payload.get("options_hash") or result.get("options_hash") or ""
    )
    bpm = float(payload.get("bpm") or result.get("bpm") or 120.0)
    midi_dir = cache.get_midi_dir(sha256, options_hash)

    existing_tracks_raw: dict[str, list[dict[str, Any]]] = dict(
        payload.get("tracks") or {}
    )

    all_track_notes: dict[MidiTrackName, list[NoteEvent]] = {}
    for tr_name, tr_list in existing_tracks_raw.items():
        t_key = cast(MidiTrackName, tr_name)
        all_track_notes[t_key] = [
            NoteEvent(
                pitch=int(n["pitch"]),
                start=float(n["start"]),
                end=float(n["end"]),
                velocity=int(n.get("velocity", 90)),
                pan_score=float(n.get("pan_score", 0.0)),
            )
            for n in tr_list
        ]

    # Apply patched tracks atomically
    for tr_name, note_models in body.tracks.items():
        sorted_notes = sorted(
            [
                NoteEvent(
                    pitch=n.pitch,
                    start=n.start,
                    end=n.end,
                    velocity=n.velocity,
                    pan_score=n.pan_score,
                )
                for n in note_models
            ],
            key=lambda ev: (ev.start, ev.pitch),
        )
        all_track_notes[tr_name] = sorted_notes
        write_single_track_midi(
            notes=sorted_notes,
            track_name=tr_name,
            bpm=bpm,
            output_path=midi_dir / f"{tr_name}.mid",
        )

    # Rebuild multitrack .mid and notes.json atomically (os.replace inside helpers)
    write_multitrack_midi(
        tracks_notes=all_track_notes,
        bpm=bpm,
        output_path=cache.get_midi_multitrack_path(sha256, options_hash),
    )

    metadata_summary = {
        k: v for k, v in payload.items() if k != "tracks"
    }
    write_notes_json(
        tracks_notes=all_track_notes,
        metadata_summary=metadata_summary,
        output_path=notes_path,
    )

    # Update track note counts in job result & cache atomically
    prev_summaries = {
        item["track"]: dict(item) for item in (result.get("tracks") or [])
    }
    updated_summaries: list[dict[str, Any]] = []
    for tr_name in CANONICAL_TRACK_ORDER:
        if tr_name not in all_track_notes:
            continue
        notes_list = all_track_notes[tr_name]
        if tr_name in prev_summaries:
            summary = prev_summaries[tr_name]
            summary["note_count"] = len(notes_list)
        else:
            program, is_drum, _label = GM_PROGRAMS[tr_name]
            summary = {
                "track": tr_name,
                "program": program,
                "is_drum": is_drum,
                "note_count": len(notes_list),
                "raw_note_count": len(notes_list),
                "removed_ghost_notes": 0,
                "snapped_key_notes": 0,
                "download_url": (
                    f"/api/midi/{sha256}/download/{tr_name}?options_hash={options_hash}"
                ),
            }
        updated_summaries.append(summary)

    updated_result = {**result, "tracks": updated_summaries}
    cache.save_job_result(sha256, f"transcribe_midi__{options_hash}", updated_result)
    job_manager.update_job_result(job_id, updated_result)

    return MidiNotesPatchResponse(
        job_id=job_id,
        sha256=sha256,
        options_hash=options_hash,
        updated_at=time.time(),
        tracks=updated_summaries,  # type: ignore[arg-type]
    )


# IMPORTANT: register static /download/all-multitrack BEFORE /download/{track}
@router.get("/{sha256}/download/all-multitrack")
def download_all_multitrack_midi(
    request: Request,
    sha256: str,
    options_hash: str | None = Query(default=None),
) -> FileResponse:
    cache: CacheManager = request.app.state.cache
    resolved_hash = _resolve_options_hash(cache, sha256, options_hash)
    midi_path = cache.get_midi_multitrack_path(sha256, resolved_hash)
    if not midi_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Multitrack MIDI not found for sha256={sha256}, options_hash={resolved_hash}",
        )

    base_name = _resolve_base_name(cache, sha256)
    headers = {
        "Content-Disposition": build_content_disposition(
            f"{base_name}_all_multitrack.mid"
        )
    }
    return FileResponse(path=midi_path, media_type="audio/midi", headers=headers)


@router.get("/{sha256}/download/{track}")
def download_individual_midi(
    request: Request,
    sha256: str,
    track: MidiTrackName,
    options_hash: str | None = Query(default=None),
) -> FileResponse:
    cache: CacheManager = request.app.state.cache
    resolved_hash = _resolve_options_hash(cache, sha256, options_hash)
    midi_path = cache.get_midi_track_path(sha256, resolved_hash, track)
    if not midi_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"MIDI track '{track}' not found for sha256={sha256}, options_hash={resolved_hash}",
        )

    base_name = _resolve_base_name(cache, sha256)
    headers = {
        "Content-Disposition": build_content_disposition(
            f"{base_name}_{track}.mid"
        )
    }
    return FileResponse(path=midi_path, media_type="audio/midi", headers=headers)


@router.get("/{sha256}/export-daw-pack")
def export_daw_pack(
    request: Request,
    sha256: str,
    background_tasks: BackgroundTasks,
    engine: SeparationEngineId = Query(default="htdemucs_6s"),
    options_hash: str | None = Query(default=None),
) -> FileResponse:
    cache: CacheManager = request.app.state.cache
    settings: Settings = request.app.state.settings

    stem_paths = cache.get_all_stem_paths(sha256, engine)
    if stem_paths is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Separated stems not found for sha256={sha256}, engine={engine}",
        )

    resolved_hash = _resolve_options_hash(cache, sha256, options_hash)
    multitrack_path = cache.get_midi_multitrack_path(sha256, resolved_hash)
    if not multitrack_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Multitrack MIDI not found for sha256={sha256}, options_hash={resolved_hash}",
        )

    individual_paths: dict[MidiTrackName, Path] = {}
    for track_name in CANONICAL_TRACK_ORDER:
        candidate = cache.get_midi_track_path(
            sha256, resolved_hash, cast(MidiTrackName, track_name)
        )
        if candidate.exists():
            individual_paths[cast(MidiTrackName, track_name)] = candidate

    sep_meta = cache.get_job_result(sha256, f"separate_stems__{engine}") or {}
    bpm = float(sep_meta.get("bpm") or 120.0)
    key_label = str(sep_meta.get("key_label") or "C major")
    base_name = _resolve_base_name(cache, sha256)

    zip_path = build_daw_zip_pack(
        stem_paths=stem_paths,
        multitrack_midi_path=multitrack_path,
        individual_midi_paths=individual_paths,
        base_name=base_name,
        bpm=bpm,
        key_label=key_label,
        exports_dir=settings.exports_dir,
    )
    background_tasks.add_task(zip_path.unlink, missing_ok=True)

    headers = {
        "Content-Disposition": build_content_disposition(
            f"{base_name}_DAW_Pack.zip"
        )
    }
    return FileResponse(path=zip_path, media_type="application/zip", headers=headers)
