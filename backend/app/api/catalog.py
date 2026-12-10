from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import FileResponse

from app.config import Settings
from app.schemas import (
    CatalogAlbumDetailResponse,
    CatalogArtistDetailResponse,
    CatalogFilter,
    CatalogImportRequest,
    CatalogSearchResponse,
    CatalogSuggestionsResponse,
    TrackEnrichmentResponse,
    UploadResponse,
)
from app.services import catalog_service, enrichment_service
from app.services.cache import CacheManager

router = APIRouter(prefix="/api/catalog", tags=["catalog"])


@router.get("/suggestions", response_model=CatalogSuggestionsResponse)
async def get_catalog_suggestions(
    q: str = Query(..., min_length=1, max_length=200),
    country: str = Query(default="US", min_length=2, max_length=4),
) -> CatalogSuggestionsResponse:
    try:
        items = await catalog_service.get_suggestions(q, country=country)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Catalog suggestions lookup failed: {exc}",
        ) from exc
    return CatalogSuggestionsResponse(query=q.strip(), suggestions=items)


@router.get("/search", response_model=CatalogSearchResponse)
async def search_catalog_items(
    request: Request,
    q: str = Query(..., min_length=1, max_length=200),
    filter: CatalogFilter = Query("songs"),
    country: str = Query(default="US", min_length=2, max_length=4),
) -> CatalogSearchResponse:
    settings: Settings = request.app.state.settings
    try:
        return await catalog_service.search_catalog(
            q,
            filter_type=filter,
            max_duration=settings.max_duration_seconds,
            country=country,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Catalog search failed: {exc}",
        ) from exc


@router.get("/album/{browse_id}", response_model=CatalogAlbumDetailResponse)
async def get_catalog_album(
    request: Request,
    browse_id: str,
    country: str = Query(default="US", min_length=2, max_length=4),
) -> CatalogAlbumDetailResponse:
    settings: Settings = request.app.state.settings
    try:
        return await catalog_service.get_album_detail(
            browse_id,
            max_duration=settings.max_duration_seconds,
            country=country,
        )
    except catalog_service.CatalogError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Album lookup failed: {exc}",
        ) from exc


@router.get("/artist/{browse_id}", response_model=CatalogArtistDetailResponse)
async def get_catalog_artist(
    request: Request,
    browse_id: str,
    country: str = Query(default="US", min_length=2, max_length=4),
) -> CatalogArtistDetailResponse:
    settings: Settings = request.app.state.settings
    try:
        return await catalog_service.get_artist_detail(
            browse_id,
            max_duration=settings.max_duration_seconds,
            country=country,
        )
    except catalog_service.CatalogError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Artist lookup failed: {exc}",
        ) from exc


@router.post("/import", response_model=UploadResponse)
async def import_catalog_track(
    request: Request,
    payload: CatalogImportRequest,
) -> UploadResponse:
    settings: Settings = request.app.state.settings
    cache: CacheManager = request.app.state.cache
    try:
        return await asyncio.to_thread(
            catalog_service.import_youtube_audio,
            payload,
            settings,
            cache,
        )
    except catalog_service.CatalogError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Track import failed: {exc}",
        ) from exc


@router.get("/enrichment/{sha256}", response_model=TrackEnrichmentResponse)
async def get_track_enrichment(
    request: Request,
    sha256: str,
) -> TrackEnrichmentResponse:
    settings: Settings = request.app.state.settings
    cache: CacheManager = request.app.state.cache
    try:
        return await enrichment_service.enrich_track(sha256, settings, cache)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.get("/cover/{sha256}")
async def get_embedded_cover(
    request: Request,
    sha256: str,
) -> FileResponse:
    cache: CacheManager = request.app.state.cache
    cover_path = cache.get_cover_path(sha256)
    if not cover_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Embedded cover for '{sha256}' not found",
        )
    return FileResponse(path=cover_path, media_type="image/jpeg")
