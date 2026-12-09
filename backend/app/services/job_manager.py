from __future__ import annotations

import json
import multiprocessing
import queue as std_queue
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from app.schemas import JobRecord, JobType, MidiCleanOptions
from app.services.cache import CacheManager, write_json_atomic
from app.services.midi import compute_midi_options_hash
from app.services.worker_tasks import run_isolated_task


class JobManager:
    """Process-isolated asynchronous job orchestrator backed by SHA-256 cache."""

    def __init__(
        self,
        cache: CacheManager,
        jobs_dir: Path,
        ffmpeg_bin: str = "ffmpeg",
        ffprobe_bin: str = "ffprobe",
        max_duration_seconds: float = 600.0,
        basic_pitch_onnx_path: Path | None = None,
    ) -> None:
        self.cache = cache
        self.jobs_dir = jobs_dir
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.ffmpeg_bin = ffmpeg_bin
        self.ffprobe_bin = ffprobe_bin
        self.max_duration_seconds = max_duration_seconds
        self.basic_pitch_onnx_path = (
            basic_pitch_onnx_path
            or Path.home() / ".cache" / "lamina" / "models" / "nmp.onnx"
        )
        self._mp_ctx = multiprocessing.get_context("spawn")
        self._lock = threading.RLock()
        self._jobs: dict[str, JobRecord] = {}
        self._processes: dict[str, Any] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._stop_event = threading.Event()

    def _job_path(self, job_id: str) -> Path:
        return self.jobs_dir / f"{job_id}.json"

    def _resolve_cache_key(
        self,
        job_type: JobType,
        options: dict[str, Any],
    ) -> str | None:
        if job_type == "separate_stems":
            extra_keys = set(options.keys()) - {"engine"}
            if extra_keys:
                return None
            engine = str(options.get("engine", "htdemucs_6s"))
            return f"separate_stems__{engine}"
        if job_type == "transcribe_midi":
            midi_opts = MidiCleanOptions.model_validate(options)
            options_hash = compute_midi_options_hash(midi_opts)
            return f"transcribe_midi__{options_hash}"
        if not options:
            return job_type
        return None

    def _is_cache_usable(
        self,
        sha256: str,
        job_type: JobType,
        options: dict[str, Any],
    ) -> bool:
        if job_type == "separate_stems":
            engine = str(options.get("engine", "htdemucs_6s"))
            return self.cache.get_all_stem_paths(sha256, engine) is not None
        if job_type == "transcribe_midi":
            midi_opts = MidiCleanOptions.model_validate(options)
            options_hash = compute_midi_options_hash(midi_opts)
            return (
                self.cache.get_midi_multitrack_path(sha256, options_hash).exists()
                and self.cache.get_midi_notes_json_path(sha256, options_hash).exists()
            )
        return True

    def _save_job(self, record: JobRecord) -> None:
        with self._lock:
            self._jobs[record.job_id] = record
            write_json_atomic(self._job_path(record.job_id), record.model_dump())

    def _update_job(self, job_id: str, **changes: Any) -> JobRecord:
        with self._lock:
            current = self._jobs[job_id]
            updated = current.model_copy(
                update={**changes, "updated_at": time.time()}
            )
            self._jobs[job_id] = updated
            write_json_atomic(self._job_path(job_id), updated.model_dump())
            return updated

    def submit_job(
        self,
        sha256: str,
        job_type: JobType,
        force: bool = False,
        options: dict[str, Any] | None = None,
    ) -> JobRecord:
        opts = dict(options or {})
        audio_path = self.cache.get_audio_path(sha256)
        if audio_path is None:
            raise FileNotFoundError(f"No uploaded audio found for sha256={sha256}")

        if job_type == "transcribe_midi":
            midi_opts = MidiCleanOptions.model_validate(opts)
            if self.cache.get_all_stem_paths(sha256, midi_opts.engine) is None:
                raise FileNotFoundError(
                    f"Separated stems not found for sha256={sha256}, engine={midi_opts.engine}. "
                    "Run 6-stem separation before MIDI transcription."
                )

        cache_key = self._resolve_cache_key(job_type, opts)
        if (
            not force
            and cache_key is not None
            and self._is_cache_usable(sha256, job_type, opts)
        ):
            cached_result = self.cache.get_job_result(sha256, cache_key)
            if cached_result is not None:
                if job_type == "transcribe_midi" and "options_hash" in cached_result:
                    self.cache.save_latest_midi_hash(
                        sha256, str(cached_result["options_hash"])
                    )
                now = time.time()
                record = JobRecord(
                    job_id=uuid.uuid4().hex,
                    sha256=sha256,
                    job_type=job_type,
                    status="succeeded",
                    progress=100.0,
                    stage="cache_hit",
                    cached=True,
                    worker_pid=None,
                    created_at=now,
                    updated_at=now,
                    result=cached_result,
                )
                self._save_job(record)
                return record

        now = time.time()
        job_id = uuid.uuid4().hex
        record = JobRecord(
            job_id=job_id,
            sha256=sha256,
            job_type=job_type,
            status="queued",
            progress=0.0,
            stage="queued",
            cached=False,
            worker_pid=None,
            created_at=now,
            updated_at=now,
        )
        self._save_job(record)

        event_queue = self._mp_ctx.Queue()
        proc = self._mp_ctx.Process(
            target=run_isolated_task,
            args=(
                job_type,
                str(audio_path),
                sha256,
                str(self.cache.cache_dir),
                self.ffmpeg_bin,
                self.ffprobe_bin,
                self.max_duration_seconds,
                str(self.basic_pitch_onnx_path),
                opts,
                event_queue,
            ),
            daemon=False,
        )
        proc.start()

        with self._lock:
            self._processes[job_id] = proc

        monitor = threading.Thread(
            target=self._monitor_worker,
            args=(job_id, sha256, job_type, cache_key, proc, event_queue),
            daemon=True,
            name=f"lamina-job-{job_id[:8]}",
        )
        with self._lock:
            self._threads[job_id] = monitor
        monitor.start()

        return record

    def _monitor_worker(
        self,
        job_id: str,
        sha256: str,
        job_type: JobType,
        cache_key: str | None,
        proc: Any,
        event_queue: Any,
    ) -> None:
        terminal_received = False
        try:
            while not self._stop_event.is_set():
                try:
                    event_name, payload = event_queue.get(timeout=0.05)
                except std_queue.Empty:
                    if not proc.is_alive():
                        while True:
                            try:
                                event_name, payload = event_queue.get_nowait()
                                terminal_received = (
                                    self._apply_event(
                                        job_id,
                                        sha256,
                                        job_type,
                                        cache_key,
                                        event_name,
                                        payload,
                                    )
                                    or terminal_received
                                )
                            except std_queue.Empty:
                                break
                        break
                    continue

                terminal_received = (
                    self._apply_event(
                        job_id, sha256, job_type, cache_key, event_name, payload
                    )
                    or terminal_received
                )
                if terminal_received:
                    break

            proc.join(timeout=5.0)
            if not terminal_received:
                exitcode = proc.exitcode
                self._update_job(
                    job_id,
                    status="failed",
                    stage="worker_crashed",
                    error=f"Worker process exited unexpectedly with code {exitcode}",
                    stderr=f"Process terminated without terminal event (exitcode={exitcode})",
                )
        finally:
            try:
                event_queue.close()
                event_queue.join_thread()
            except Exception:
                pass
            with self._lock:
                self._processes.pop(job_id, None)
                self._threads.pop(job_id, None)

    def _apply_event(
        self,
        job_id: str,
        sha256: str,
        job_type: JobType,
        cache_key: str | None,
        event_name: str,
        payload: dict[str, Any],
    ) -> bool:
        if event_name == "started":
            self._update_job(
                job_id,
                status="running",
                worker_pid=payload.get("worker_pid"),
                stage=payload.get("stage", "running"),
                progress=float(payload.get("progress", 5.0)),
            )
            return False

        if event_name == "progress":
            self._update_job(
                job_id,
                status="running",
                stage=payload.get("stage", "running"),
                progress=float(payload.get("progress", 50.0)),
            )
            return False

        if event_name == "succeeded":
            result = payload.get("result") or {}
            if cache_key is not None:
                self.cache.save_job_result(sha256, cache_key, result)
            if job_type == "transcribe_midi" and "options_hash" in result:
                self.cache.save_latest_midi_hash(sha256, str(result["options_hash"]))
            self._update_job(
                job_id,
                status="succeeded",
                progress=100.0,
                stage="completed",
                worker_pid=payload.get("worker_pid"),
                result=result,
            )
            return True

        if event_name == "failed":
            self._update_job(
                job_id,
                status="failed",
                stage="failed",
                worker_pid=payload.get("worker_pid"),
                error=payload.get("error"),
                stderr=payload.get("stderr"),
            )
            return True

        return False

    def get_job(self, job_id: str) -> JobRecord | None:
        with self._lock:
            if job_id in self._jobs:
                return self._jobs[job_id]
        path = self._job_path(job_id)
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return JobRecord.model_validate(data)

    def list_jobs(self) -> list[JobRecord]:
        with self._lock:
            records_by_id = dict(self._jobs)
        for path in self.jobs_dir.glob("*.json"):
            job_id = path.stem
            if job_id not in records_by_id:
                data = json.loads(path.read_text(encoding="utf-8"))
                records_by_id[job_id] = JobRecord.model_validate(data)
        return sorted(records_by_id.values(), key=lambda r: r.created_at, reverse=True)

    def shutdown(self) -> None:
        self._stop_event.set()
        with self._lock:
            procs = list(self._processes.values())
            threads = list(self._threads.values())

        for proc in procs:
            if proc.is_alive():
                proc.terminate()
            proc.join(timeout=2.0)

        for thread in threads:
            thread.join(timeout=2.0)
