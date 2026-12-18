from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.audio import router as audio_router
from app.api.catalog import router as catalog_router
from app.api.jobs import router as jobs_router
from app.api.library import router as library_router
from app.api.midi import router as midi_router
from app.api.system import router as system_router
from app.api.tracks import router as tracks_router
from app.api.uploads import router as uploads_router
from app.config import Settings, resolve_ffmpeg_bin, resolve_ffprobe_bin
from app.schemas import HealthResponse
from app.services.cache import CacheManager
from app.services.job_manager import JobManager


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved_settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        resolved_settings.ensure_dirs()
        cache = CacheManager(resolved_settings.cache_dir)
        job_manager = JobManager(
            cache=cache,
            jobs_dir=resolved_settings.jobs_dir,
            ffmpeg_bin=resolve_ffmpeg_bin(resolved_settings.ffmpeg_bin),
            ffprobe_bin=resolve_ffprobe_bin(resolved_settings.ffprobe_bin),
            max_duration_seconds=resolved_settings.max_duration_seconds,
            basic_pitch_onnx_path=resolved_settings.basic_pitch_onnx_path,
        )
        app.state.settings = resolved_settings
        app.state.cache = cache
        app.state.job_manager = job_manager
        try:
            yield
        finally:
            job_manager.shutdown()

    app = FastAPI(
        title="Lamina Studio API",
        version="1.2.1",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "tauri://localhost",
            "http://tauri.localhost",
            "https://tauri.localhost",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Content-Disposition"],
    )

    @app.get("/api/health", response_model=HealthResponse, tags=["health"])
    def health() -> HealthResponse:
        return HealthResponse(status="ok", service="lamina", milestone="M4")

    app.include_router(uploads_router)
    app.include_router(jobs_router)
    app.include_router(audio_router)
    app.include_router(midi_router)
    app.include_router(catalog_router)
    app.include_router(library_router)
    app.include_router(tracks_router)
    app.include_router(system_router)
    return app


app = create_app()
