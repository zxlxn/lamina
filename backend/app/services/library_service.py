from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from app.schemas import (
    LibraryDeleteResponse,
    LibraryOpenResponse,
    LibraryTrackItem,
    MidiEngineId,
    SeparationEngineId,
    TrackEnrichmentResponse,
)
from app.services.cache import CacheManager
from app.services.job_manager import JobManager

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SEP_ENGINES: tuple[SeparationEngineId, ...] = (
    "htdemucs_6s",
    "bs_roformer_sw",
    "roformer_hybrid",
)


class LibraryValidationError(ValueError):
    """Raised when a library track identifier is malformed."""


class LibraryNotFoundError(FileNotFoundError):
    """Raised when a requested track does not exist in the local cache."""


class LibraryConflictError(RuntimeError):
    """Raised when a track cannot be deleted while an active worker is running."""


def validate_sha256(sha256: str) -> str:
    clean = sha256.strip().lower()
    if not _SHA256_RE.match(clean):
        raise LibraryValidationError(f"Invalid track SHA-256 identifier: {sha256!r}")
    return clean


def _safe_mtime(path: Path) -> float:
    try:
        return float(path.stat().st_mtime)
    except OSError:
        return 0.0


def _resolve_separation_result(
    cache: CacheManager,
    sha256: str,
) -> tuple[dict[str, Any] | None, SeparationEngineId | None, float]:
    best_result: dict[str, Any] | None = None
    best_engine: SeparationEngineId | None = None
    best_mtime = 0.0

    for eng in _SEP_ENGINES:
        if cache.get_all_stem_paths(sha256, eng) is None:
            continue
        res = cache.get_job_result(sha256, f"separate_stems__{eng}")
        if res is None:
            continue
        job_file = cache._jobs_cache_dir(sha256) / f"separate_stems__{eng}.json"
        mtime = _safe_mtime(job_file)
        if best_result is None or mtime >= best_mtime:
            best_result = res
            best_engine = eng
            best_mtime = mtime

    return best_result, best_engine, best_mtime


def _resolve_latest_midi_result(
    cache: CacheManager,
    sha256: str,
) -> tuple[dict[str, Any] | None, float]:
    latest_hash = cache.get_latest_midi_hash(sha256)
    hashes_to_check: list[str] = []
    if latest_hash:
        hashes_to_check.append(latest_hash)

    midi_root = cache._entry_dir(sha256) / "midi"
    if midi_root.exists():
        for sub in midi_root.iterdir():
            if sub.is_dir() and sub.name not in hashes_to_check:
                hashes_to_check.append(sub.name)

    for opt_hash in hashes_to_check:
        notes_path = cache.get_midi_notes_json_path(sha256, opt_hash)
        multi_path = cache.get_midi_multitrack_path(sha256, opt_hash)
        if not (notes_path.exists() and multi_path.exists()):
            continue
        res = cache.get_job_result(sha256, f"transcribe_midi__{opt_hash}")
        if res is not None:
            job_file = cache._jobs_cache_dir(sha256) / f"transcribe_midi__{opt_hash}.json"
            return res, max(_safe_mtime(job_file), _safe_mtime(notes_path))

    return None, 0.0


def _resolve_artwork_url(
    cache: CacheManager,
    sha256: str,
    enrichment: dict[str, Any] | None,
    source_meta: dict[str, Any] | None,
) -> str | None:
    cover_path = cache.get_cover_path(sha256)
    if cover_path.exists() and cover_path.stat().st_size > 256:
        return f"/api/catalog/cover/{sha256}"
    if enrichment:
        cov = str(enrichment.get("cover_url") or "").strip()
        if cov:
            return cov
    if source_meta:
        thumb = str(source_meta.get("thumbnail_url") or "").strip()
        if thumb:
            return thumb
    return None


def list_library_tracks(
    cache: CacheManager,
    job_manager: JobManager | None = None,
) -> list[LibraryTrackItem]:
    if not cache.cache_dir.exists():
        return []

    items: list[LibraryTrackItem] = []
    for entry_dir in cache.cache_dir.iterdir():
        if not entry_dir.is_dir():
            continue
        sha256 = entry_dir.name.lower()
        if not _SHA256_RE.match(sha256):
            continue
        upload = cache.get_upload(sha256)
        if upload is None or cache.get_audio_path(sha256) is None:
            continue

        source_meta = cache.get_source_meta(sha256) or {}
        enrichment = cache.get_enrichment(sha256)
        sep_res, sep_engine, sep_mtime = _resolve_separation_result(cache, sha256)
        midi_res, midi_mtime = _resolve_latest_midi_result(cache, sha256)

        fallback_title = Path(upload.filename).stem.strip() or upload.filename
        title = (
            str((enrichment or {}).get("title") or "").strip()
            or str(source_meta.get("title") or "").strip()
            or fallback_title
        )
        artist = (
            str((enrichment or {}).get("artist") or "").strip()
            or str(source_meta.get("artist") or "").strip()
            or None
        )
        album = (
            str((enrichment or {}).get("album") or "").strip()
            or str(source_meta.get("album") or "").strip()
            or None
        )

        artwork_url = _resolve_artwork_url(cache, sha256, enrichment, source_meta)
        bpm_val: float | None = None
        key_label: str | None = None
        if sep_res is not None:
            raw_bpm = sep_res.get("bpm")
            if isinstance(raw_bpm, (int, float)) and raw_bpm > 0:
                bpm_val = round(float(raw_bpm), 1)
            raw_key = str(sep_res.get("key_label") or "").strip()
            key_label = raw_key or None

        midi_engine: MidiEngineId | None = None
        if midi_res is not None:
            raw_me = midi_res.get("midi_engine")
            if raw_me in ("dettato", "basic_pitch"):
                midi_engine = raw_me

        active_job_id: str | None = None
        active_job_type = None
        active_job_status = None
        active_job_stage: str | None = None
        active_job_progress: float | None = None
        active_job_eta_seconds: float | None = None
        active_job_error: str | None = None
        queue_position: int | None = None
        job_updated_at = 0.0

        if job_manager is not None:
            snap_job, q_pos = job_manager.get_track_job_snapshot(sha256)
            if snap_job is not None:
                suppress_stale_fail = False
                if snap_job.status == "failed":
                    if (
                        snap_job.job_type == "separate_stems"
                        and sep_res is not None
                        and snap_job.updated_at < sep_mtime
                    ) or (
                        snap_job.job_type == "transcribe_midi"
                        and midi_res is not None
                        and snap_job.updated_at < midi_mtime
                    ):
                        suppress_stale_fail = True
                if not suppress_stale_fail and snap_job.status in (
                    "running",
                    "queued",
                    "paused",
                    "failed",
                ):
                    active_job_id = snap_job.job_id
                    active_job_type = snap_job.job_type
                    active_job_status = snap_job.status
                    active_job_stage = snap_job.stage
                    active_job_progress = snap_job.progress
                    active_job_eta_seconds = snap_job.eta_seconds
                    active_job_error = snap_job.error
                    queue_position = q_pos
                    job_updated_at = snap_job.updated_at

        updated_at = max(
            _safe_mtime(cache._upload_meta_path(sha256)),
            _safe_mtime(cache.get_enrichment_path(sha256)),
            sep_mtime,
            midi_mtime,
            job_updated_at,
        )

        items.append(
            LibraryTrackItem(
                sha256=sha256,
                title=title,
                artist=artist,
                album=album,
                artwork_url=artwork_url,
                duration_seconds=upload.metadata.duration_seconds,
                bpm=bpm_val,
                key_label=key_label,
                has_stems=sep_res is not None,
                has_midi=midi_res is not None,
                separation_engine=sep_engine,
                midi_engine=midi_engine,
                updated_at=updated_at,
                active_job_id=active_job_id,
                active_job_type=active_job_type,
                active_job_status=active_job_status,
                active_job_stage=active_job_stage,
                active_job_progress=active_job_progress,
                active_job_eta_seconds=active_job_eta_seconds,
                active_job_error=active_job_error,
                queue_position=queue_position,
            )
        )

    items.sort(key=lambda item: item.updated_at, reverse=True)
    return items


def open_library_track(
    sha256: str,
    cache: CacheManager,
    job_manager: JobManager,
) -> LibraryOpenResponse:
    clean_sha = validate_sha256(sha256)
    upload = cache.get_upload(clean_sha)
    if upload is None or cache.get_audio_path(clean_sha) is None:
        raise LibraryNotFoundError(f"Track not found in library: {clean_sha}")

    sep_res, _sep_engine, _ = _resolve_separation_result(cache, clean_sha)
    midi_res, _ = _resolve_latest_midi_result(cache, clean_sha)

    midi_job_id: str | None = None
    if midi_res is not None:
        midi_job = job_manager.ensure_cached_midi_job(clean_sha, midi_res)
        midi_job_id = midi_job.job_id

    active_sep_job, active_midi_job = job_manager.get_active_jobs_for_sha(clean_sha)

    enrichment_dto: TrackEnrichmentResponse | None = None
    raw_enrichment = cache.get_enrichment(clean_sha)
    if raw_enrichment is not None:
        try:
            enrichment_dto = TrackEnrichmentResponse.model_validate(raw_enrichment)
        except Exception:
            enrichment_dto = None

    return LibraryOpenResponse(
        upload=upload,
        separation=sep_res,
        midi_result=midi_res,
        midi_job_id=midi_job_id,
        enrichment=enrichment_dto,
        active_separation_job=active_sep_job,
        active_midi_job=active_midi_job,
    )


def delete_library_track(
    sha256: str,
    cache: CacheManager,
    job_manager: JobManager,
) -> LibraryDeleteResponse:
    clean_sha = validate_sha256(sha256)
    entry_dir = cache._entry_dir(clean_sha)
    if not entry_dir.exists():
        raise LibraryNotFoundError(f"Track not found in library: {clean_sha}")

    if job_manager.has_active_job_for_sha(clean_sha):
        raise LibraryConflictError(
            "Cannot delete track while separation or transcription is still running"
        )

    removed_jobs = job_manager.delete_jobs_for_sha(clean_sha)
    shutil.rmtree(entry_dir)
    return LibraryDeleteResponse(
        sha256=clean_sha,
        deleted=True,
        removed_jobs=removed_jobs,
    )
