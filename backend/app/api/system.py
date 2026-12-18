from __future__ import annotations

import os
import shutil
from pathlib import Path

from fastapi import APIRouter, Request

from app.config import (
    Settings,
    configure_torch_runtime,
    resolve_default_separation_engine,
    resolve_torch_device,
)
from app.schemas import (
    CacheClearRequest,
    CacheClearResponse,
    CpuThreadPreset,
    SystemHardwareResponse,
    SystemSettingsPatchRequest,
)
from app.services.cache import CacheManager
from app.services.job_manager import JobManager

router = APIRouter(prefix="/api/system", tags=["system"])

_APP_VERSION = "1.2.1"


def _dir_size_bytes(root: Path) -> int:
    if not root.exists():
        return 0
    total = 0
    for item in root.rglob("*"):
        try:
            if item.is_file() and not item.is_symlink():
                total += item.stat().st_size
        except OSError:
            continue
    return total


def _compute_temp_size_bytes(settings: Settings) -> int:
    total = _dir_size_bytes(settings.uploads_dir)
    if settings.cache_dir.exists():
        for entry in settings.cache_dir.iterdir():
            if not entry.is_dir():
                continue
            total += _dir_size_bytes(entry / "exports")
            for tmp_item in entry.rglob("*.tmp"):
                try:
                    if tmp_item.is_file():
                        total += tmp_item.stat().st_size
                except OSError:
                    continue
    return total


def _preset_to_threads(preset: CpuThreadPreset, cpu_cores: int) -> int:
    cores = max(1, cpu_cores)
    if preset == "quiet_50":
        return max(1, int(cores * 0.50))
    if preset == "max_100":
        return cores
    return max(1, int(cores * 0.75))


def _resolve_gpu_info(device: str) -> tuple[str, str | None]:
    if device == "cuda":
        gpu_name: str | None = None
        try:
            import torch  # type: ignore[import-not-found]

            if torch.cuda.is_available():
                gpu_name = str(torch.cuda.get_device_name(0))
        except Exception:
            gpu_name = None
        return "NVIDIA CUDA", gpu_name
    if device == "mps":
        return "Apple MPS", "Apple Silicon GPU"
    return "CPU", None


def _build_hardware_response(request: Request) -> SystemHardwareResponse:
    settings: Settings = request.app.state.settings
    device = resolve_torch_device()
    device_label, gpu_name = _resolve_gpu_info(device)
    cpu_cores = os.cpu_count() or 1
    preset: CpuThreadPreset = getattr(request.app.state, "cpu_thread_preset", "auto_75")
    cpu_threads = _preset_to_threads(preset, cpu_cores)

    cache_bytes = (
        _dir_size_bytes(settings.cache_dir)
        + _dir_size_bytes(settings.jobs_dir)
        + _dir_size_bytes(settings.uploads_dir)
    )
    temp_bytes = _compute_temp_size_bytes(settings)

    return SystemHardwareResponse(
        device=device,
        device_label=device_label,
        gpu_name=gpu_name,
        cpu_cores=cpu_cores,
        cpu_thread_preset=preset,
        cpu_threads=cpu_threads,
        default_separation_engine=resolve_default_separation_engine(device),
        cache_size_bytes=cache_bytes,
        cache_size_mb=round(cache_bytes / (1024.0 * 1024.0), 2),
        temp_size_bytes=temp_bytes,
        temp_size_mb=round(temp_bytes / (1024.0 * 1024.0), 2),
        app_version=_APP_VERSION,
    )


@router.get("/hardware", response_model=SystemHardwareResponse)
def get_system_hardware(request: Request) -> SystemHardwareResponse:
    return _build_hardware_response(request)


@router.patch("/settings", response_model=SystemHardwareResponse)
def patch_system_settings(
    request: Request,
    body: SystemSettingsPatchRequest,
) -> SystemHardwareResponse:
    cpu_cores = os.cpu_count() or 1
    threads = _preset_to_threads(body.cpu_thread_preset, cpu_cores)
    request.app.state.cpu_thread_preset = body.cpu_thread_preset
    os.environ["LAMINA_CPU_THREADS"] = str(threads)
    configure_torch_runtime(resolve_torch_device())
    return _build_hardware_response(request)


@router.post("/cache/clear", response_model=CacheClearResponse)
def post_clear_cache(
    request: Request,
    body: CacheClearRequest | None = None,
) -> CacheClearResponse:
    settings: Settings = request.app.state.settings
    cache: CacheManager = request.app.state.cache
    job_manager: JobManager = request.app.state.job_manager
    req = body or CacheClearRequest()
    pinned = {s.strip().lower() for s in req.pinned_sha256s if s.strip()}

    freed_bytes = 0
    removed_tracks = 0

    # 1. Remove leftover staged upload files
    if settings.uploads_dir.exists():
        for item in list(settings.uploads_dir.iterdir()):
            try:
                if item.is_file():
                    sz = item.stat().st_size
                    item.unlink(missing_ok=True)
                    freed_bytes += sz
                elif item.is_dir():
                    sz = _dir_size_bytes(item)
                    shutil.rmtree(item, ignore_errors=True)
                    freed_bytes += sz
            except OSError:
                continue

    # 2. Remove exported MP3/WAV derivatives & stale .tmp files inside track cache dirs
    if settings.cache_dir.exists():
        for entry in list(settings.cache_dir.iterdir()):
            if not entry.is_dir():
                continue
            sha = entry.name.lower()
            exports_dir = entry / "exports"
            if exports_dir.exists():
                sz = _dir_size_bytes(exports_dir)
                shutil.rmtree(exports_dir, ignore_errors=True)
                freed_bytes += sz

            for tmp_item in list(entry.rglob("*.tmp")):
                try:
                    if tmp_item.is_file():
                        sz = tmp_item.stat().st_size
                        tmp_item.unlink(missing_ok=True)
                        freed_bytes += sz
                except OSError:
                    continue

            if (
                req.clear_tracks
                and sha not in pinned
                and not job_manager.has_active_job_for_sha(sha)
            ):
                active_sep, active_midi = job_manager.get_active_jobs_for_sha(sha)
                if active_sep is None and active_midi is None:
                    sz = _dir_size_bytes(entry)
                    job_manager.delete_jobs_for_sha(sha)
                    shutil.rmtree(entry, ignore_errors=True)
                    freed_bytes += sz
                    removed_tracks += 1

    # 3. Clean terminal job artifacts in jobs_dir
    for rec in job_manager.list_jobs():
        if rec.status in ("succeeded", "failed"):
            j_file = job_manager.jobs_dir / f"{rec.job_id}.json"
            j_ctrl = job_manager.jobs_dir / rec.job_id
            if j_ctrl.exists():
                sz = _dir_size_bytes(j_ctrl)
                shutil.rmtree(j_ctrl, ignore_errors=True)
                freed_bytes += sz
            if j_file.exists():
                try:
                    sz = j_file.stat().st_size
                    j_file.unlink(missing_ok=True)
                    freed_bytes += sz
                except OSError:
                    pass

    remaining_bytes = (
        _dir_size_bytes(settings.cache_dir)
        + _dir_size_bytes(settings.jobs_dir)
        + _dir_size_bytes(settings.uploads_dir)
    )
    return CacheClearResponse(
        freed_bytes=freed_bytes,
        freed_mb=round(freed_bytes / (1024.0 * 1024.0), 2),
        remaining_cache_mb=round(remaining_bytes / (1024.0 * 1024.0), 2),
        removed_tracks=removed_tracks,
    )
