from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request, status
from fastapi.responses import FileResponse

from app.config import Settings, resolve_ffmpeg_bin
from app.schemas import (
    AudioExportFormat,
    AudioTrackName,
    EngineInfo,
    ExportMixRequest,
    SeparationEngineId,
)
from app.services.audio_export import (
    build_content_disposition,
    ensure_stem_mp3,
    render_custom_mix,
)
from app.services.cache import CacheManager
from app.services.separation import list_engines

router = APIRouter(prefix="/api/audio", tags=["audio"])


def _resolve_base_name(cache: CacheManager, sha256: str) -> str:
    upload = cache.get_upload(sha256)
    if upload is None:
        return "lamina_track"
    stem = Path(upload.filename).stem.strip()
    return stem or "lamina_track"


@router.get("/engines", response_model=list[EngineInfo])
def get_engines() -> list[EngineInfo]:
    return list_engines()


_ORIGINAL_MEDIA_TYPES: dict[str, str] = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
}


@router.get("/{sha256}/original")
def stream_original_audio(
    request: Request,
    sha256: str,
) -> FileResponse:
    cache: CacheManager = request.app.state.cache
    audio_path = cache.get_audio_path(sha256)
    if audio_path is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Original audio not found for sha256={sha256}",
        )
    media_type = _ORIGINAL_MEDIA_TYPES.get(
        audio_path.suffix.lower(), "application/octet-stream"
    )
    return FileResponse(path=audio_path, media_type=media_type)


@router.get("/{sha256}/stems/{track}")
def stream_stem(
    request: Request,
    sha256: str,
    track: AudioTrackName,
    engine: SeparationEngineId = Query(default="htdemucs_6s"),
) -> FileResponse:
    cache: CacheManager = request.app.state.cache
    stem_path = cache.get_stem_path(sha256, engine, track)
    if stem_path is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Stem '{track}' not found for sha256={sha256}, engine={engine}",
        )
    return FileResponse(path=stem_path, media_type="audio/wav")


@router.get("/{sha256}/download/{track}")
def download_stem(
    request: Request,
    sha256: str,
    track: AudioTrackName,
    format: AudioExportFormat = Query(default="mp3"),
    engine: SeparationEngineId = Query(default="htdemucs_6s"),
) -> FileResponse:
    cache: CacheManager = request.app.state.cache
    settings: Settings = request.app.state.settings

    stem_wav = cache.get_stem_path(sha256, engine, track)
    if stem_wav is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Stem '{track}' not found for sha256={sha256}, engine={engine}",
        )

    base_name = _resolve_base_name(cache, sha256)
    download_filename = f"{base_name}_{track}.{format}"
    headers = {"Content-Disposition": build_content_disposition(download_filename)}

    if format == "wav":
        return FileResponse(path=stem_wav, media_type="audio/wav", headers=headers)

    target_mp3 = cache.get_stem_export_path(sha256, engine, track, "mp3")
    try:
        mp3_path = ensure_stem_mp3(
            stem_wav=stem_wav,
            target_mp3=target_mp3,
            ffmpeg_bin=resolve_ffmpeg_bin(settings.ffmpeg_bin),
        )
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc

    return FileResponse(path=mp3_path, media_type="audio/mpeg", headers=headers)


@router.post("/{sha256}/export-mix")
def export_custom_mix(
    request: Request,
    sha256: str,
    body: ExportMixRequest,
    background_tasks: BackgroundTasks,
) -> FileResponse:
    cache: CacheManager = request.app.state.cache
    settings: Settings = request.app.state.settings

    stem_paths: dict[AudioTrackName, Path] = dict(
        cache.get_all_stem_paths(sha256, body.engine) or {}
    )
    if not stem_paths:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Separated stems not found for sha256={sha256}, engine={body.engine}",
        )
    split_paths = cache.get_guitar_split_paths(sha256, body.engine)
    if split_paths:
        stem_paths["guitar_1"] = split_paths["guitar_1"]
        stem_paths["guitar_2"] = split_paths["guitar_2"]

    try:
        out_path = render_custom_mix(
            stem_paths=stem_paths,
            tracks=body.tracks,
            output_format=body.format,
            exports_dir=settings.exports_dir,
            ffmpeg_bin=resolve_ffmpeg_bin(settings.ffmpeg_bin),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except (FileNotFoundError, RuntimeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc

    background_tasks.add_task(out_path.unlink, missing_ok=True)

    base_name = _resolve_base_name(cache, sha256)
    download_filename = f"{base_name}_custom_MR.{body.format}"
    headers = {"Content-Disposition": build_content_disposition(download_filename)}
    media_type = "audio/mpeg" if body.format == "mp3" else "audio/wav"
    return FileResponse(path=out_path, media_type=media_type, headers=headers)
