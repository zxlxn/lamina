from __future__ import annotations

import hashlib
import uuid
from pathlib import Path

import aiofiles
from fastapi import APIRouter, File, HTTPException, Request, UploadFile, status

from app.config import Settings, resolve_ffprobe_bin
from app.schemas import UploadResponse
from app.services.audio_metadata import AudioValidationError, probe_audio_metadata
from app.services.cache import CacheManager

router = APIRouter(prefix="/api/uploads", tags=["uploads"])


@router.post("", response_model=UploadResponse)
async def upload_audio(
    request: Request,
    file: UploadFile = File(...),
) -> UploadResponse:
    settings: Settings = request.app.state.settings
    cache: CacheManager = request.app.state.cache

    original_name = Path(file.filename or "upload").name
    ext = Path(original_name).suffix.lower()
    if ext not in settings.allowed_extensions:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Unsupported audio format '{ext or '(none)'}'. "
                f"Allowed: {', '.join(settings.allowed_extensions)}"
            ),
        )

    settings.ensure_dirs()
    temp_path = settings.uploads_dir / f"{uuid.uuid4().hex}{ext}"
    hasher = hashlib.sha256()
    total_bytes = 0

    try:
        async with aiofiles.open(temp_path, "wb") as out:
            while True:
                chunk = await file.read(settings.upload_chunk_size)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > settings.max_upload_bytes:
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail=(
                            f"File exceeds maximum size limit of "
                            f"{settings.max_upload_bytes} bytes"
                        ),
                    )
                hasher.update(chunk)
                await out.write(chunk)

        if total_bytes == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded audio file is empty",
            )

        sha256 = hasher.hexdigest()
        cached_upload = cache.get_upload(sha256)
        if cached_upload is not None:
            return cached_upload

        try:
            metadata = probe_audio_metadata(
                temp_path,
                max_duration_seconds=settings.max_duration_seconds,
                ffprobe_bin=resolve_ffprobe_bin(settings.ffprobe_bin),
            )
        except AudioValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

        return cache.save_upload(
            sha256=sha256,
            temp_file=temp_path,
            extension=ext,
            filename=original_name,
            metadata=metadata,
        )
    finally:
        await file.close()
        if temp_path.exists():
            temp_path.unlink()
