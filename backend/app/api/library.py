from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status

from app.schemas import (
    LibraryDeleteResponse,
    LibraryListResponse,
    LibraryOpenResponse,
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
