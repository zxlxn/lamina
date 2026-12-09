from __future__ import annotations

from pathlib import Path
from typing import cast

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request, status
from fastapi.responses import FileResponse

from app.config import Settings
from app.schemas import MidiTrackName, SeparationEngineId
from app.services.audio_export import build_content_disposition
from app.services.cache import CacheManager
from app.services.midi.exporter import CANONICAL_TRACK_ORDER, build_daw_zip_pack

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
