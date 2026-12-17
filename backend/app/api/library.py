from __future__ import annotations

from pathlib import Path
import tempfile

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from app.config import Settings
from app.schemas import (
    BundleImportResponse,
    BundleQuality,
    LibraryDeleteResponse,
    LibraryListResponse,
    LibraryOpenResponse,
)
from app.services.audio_export import build_content_disposition
from app.services.bundle_service import (
    BundleNotFoundError,
    BundleValidationError,
    export_lamina_bundle,
    import_lamina_bundle,
)
from app.services.cache import CacheManager
from app.services.job_manager import JobManager
from app.services.library_service import (
    LibraryConflictError,
    LibraryNotFoundError,
    LibraryValidationError,
    delete_library_track,
    list_library_tracks,
    open_library_track,
)

router = APIRouter(prefix="/api/library", tags=["library"])


@router.get("", response_model=LibraryListResponse)
def get_library(request: Request) -> LibraryListResponse:
    cache: CacheManager = request.app.state.cache
    job_manager: JobManager = request.app.state.job_manager
    return LibraryListResponse(
        tracks=list_library_tracks(cache, job_manager=job_manager)
    )


@router.post("/{sha256}/open", response_model=LibraryOpenResponse)
def post_open_library_track(request: Request, sha256: str) -> LibraryOpenResponse:
    cache: CacheManager = request.app.state.cache
    job_manager: JobManager = request.app.state.job_manager
    try:
        return open_library_track(sha256, cache=cache, job_manager=job_manager)
    except LibraryValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except LibraryNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.delete("/{sha256}", response_model=LibraryDeleteResponse)
def delete_track(request: Request, sha256: str) -> LibraryDeleteResponse:
    cache: CacheManager = request.app.state.cache
    job_manager: JobManager = request.app.state.job_manager
    try:
        return delete_library_track(sha256, cache=cache, job_manager=job_manager)
    except LibraryValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except LibraryNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except LibraryConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc


@router.get("/{sha256}/export-bundle")
def get_export_bundle(
    request: Request,
    sha256: str,
    quality: BundleQuality = Query(default="compact"),
) -> FileResponse:
    cache: CacheManager = request.app.state.cache
    settings: Settings = request.app.state.settings
    try:
        bundle_path, download_name = export_lamina_bundle(
            sha256=sha256,
            cache=cache,
            quality=quality,
            ffmpeg_bin=settings.ffmpeg_bin,
        )
    except LibraryValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except BundleNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    return FileResponse(
        path=bundle_path,
        media_type="application/octet-stream",
        headers={"Content-Disposition": build_content_disposition(download_name)},
        background=BackgroundTask(bundle_path.unlink, missing_ok=True),
    )


_MAX_BUNDLE_UPLOAD_BYTES = 250 * 1024 * 1024


@router.post("/import-bundle", response_model=BundleImportResponse)
async def post_import_bundle(
    request: Request,
    file: UploadFile = File(...),
) -> BundleImportResponse:
    cache: CacheManager = request.app.state.cache
    job_manager: JobManager = request.app.state.job_manager
    settings: Settings = request.app.state.settings

    filename = (file.filename or "").strip()
    if not filename.lower().endswith(".lamina"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only .lamina bundle files are supported",
        )

    tmp_file = tempfile.NamedTemporaryFile(
        prefix="lamina_upload_", suffix=".lamina", delete=False
    )
    tmp_path = Path(tmp_file.name)
    total_bytes = 0
    try:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > _MAX_BUNDLE_UPLOAD_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    detail="Uploaded .lamina bundle exceeds 250 MB limit",
                )
            tmp_file.write(chunk)
        tmp_file.close()

        return import_lamina_bundle(
            bundle_path=tmp_path,
            cache=cache,
            job_manager=job_manager,
            ffmpeg_bin=settings.ffmpeg_bin,
            ffprobe_bin=settings.ffprobe_bin,
        )
    except BundleValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    finally:
        try:
            tmp_file.close()
        except Exception:
            pass
        tmp_path.unlink(missing_ok=True)
