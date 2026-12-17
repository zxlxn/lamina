from __future__ import annotations

from collections import deque
import json
import multiprocessing
import os
import queue as std_queue
import shutil
import threading
import time
import traceback
import uuid
from pathlib import Path
from typing import Any

from app.config import resolve_default_separation_engine
from app.schemas import JobRecord, JobType, MidiCleanOptions
from app.services.cache import CacheManager, write_json_atomic
from app.services.midi import compute_midi_options_hash
from app.services.worker_tasks import run_isolated_task

MAX_CONCURRENT_JOBS = 1


class JobNotFoundError(KeyError):
    """Raised when a requested job ID does not exist."""


class JobConflictError(RuntimeError):
    """Raised when a job transition is invalid for its current state."""


_POST_STAGES = {
    "writing_stems",
    "computing_peaks",
    "cleaning_midi",
    "building_multitrack",
}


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
        max_concurrent_jobs: int = MAX_CONCURRENT_JOBS,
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
        self.max_concurrent_jobs = max(1, int(max_concurrent_jobs))
        self._mp_ctx = multiprocessing.get_context("spawn")
        self._lock = threading.RLock()
        self._jobs: dict[str, JobRecord] = {}
        self._processes: dict[str, Any] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._eta_states: dict[str, dict[str, Any]] = {}
        self._pending_queue: deque[str] = deque()
        self._pending_specs: dict[str, dict[str, Any]] = {}
        self._active_specs: dict[str, dict[str, Any]] = {}
        self._paused_specs: dict[str, dict[str, Any]] = {}
        self._active_job_ids: set[str] = set()
        self._run_flags: dict[str, dict[str, threading.Event]] = {}
        self._stop_event = threading.Event()

    def _job_control_dir(self, job_id: str) -> Path:
        ctrl = self.jobs_dir / job_id
        ctrl.mkdir(parents=True, exist_ok=True)
        return ctrl

    def _init_eta_state(
        self,
        job_id: str,
        sha256: str,
        job_type: JobType,
        options: dict[str, Any],
    ) -> float:
        upload = self.cache.get_upload(sha256)
        duration = float(upload.metadata.duration_seconds) if upload else 180.0
        if job_type == "separate_stems":
            initial_eta = max(6.0, round(duration * 0.42 + 6.0, 1))
        elif job_type == "transcribe_midi":
            midi_eng = str(options.get("midi_engine") or options.get("engine") or "dettato")
            if midi_eng == "dettato":
                initial_eta = max(6.0, round(duration * 0.35 + 6.0, 1))
            else:
                initial_eta = max(3.0, round(duration * 0.08 + 3.0, 1))
        else:
            initial_eta = 2.0

        now = time.time()
        with self._lock:
            self._eta_states[job_id] = {
                "initial_eta": initial_eta,
                "infer_start_ts": None,
                "last_eta_sec": initial_eta,
                "last_eta_ts": now,
                "calibrated": False,
            }
        return initial_eta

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
            engine = str(options.get("engine") or resolve_default_separation_engine())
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
            engine = str(options.get("engine") or resolve_default_separation_engine())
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
            if self.cache.get_all_stem_paths(sha256, midi_opts.separation_engine) is None:
                raise FileNotFoundError(
                    f"Separated stems not found for sha256={sha256}, "
                    f"engine={midi_opts.separation_engine}. "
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
                    started_at=now,
                    elapsed_seconds=0.0,
                    eta_seconds=0.0,
                    result=cached_result,
                )
                self._save_job(record)
                return record

        # Deduplicate matching queued/running job unless force=True
        if not force:
            with self._lock:
                for existing in self._jobs.values():
                    if existing.sha256 != sha256 or existing.job_type != job_type:
                        continue
                    if existing.status not in ("queued", "running"):
                        continue
                    spec = (
                        self._active_specs.get(existing.job_id)
                        or self._pending_specs.get(existing.job_id)
                    )
                    if spec is not None:
                        same_target = (
                            spec.get("cache_key") == cache_key
                            if cache_key is not None
                            else spec.get("options") == opts
                        )
                        if same_target:
                            return self._with_live_timing(
                                existing, self._eta_states.get(existing.job_id)
                            )

        now = time.time()
        job_id = uuid.uuid4().hex
        with self._lock:
            initial_eta = self._init_eta_state(job_id, sha256, job_type, opts)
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
                eta_seconds=initial_eta,
            )
            self._save_job(record)
            self._pending_specs[job_id] = {
                "sha256": sha256,
                "job_type": job_type,
                "audio_path": str(audio_path),
                "cache_key": cache_key,
                "options": opts,
            }
            self._pending_queue.append(job_id)
            self._dispatch_next()
            current = self._jobs[job_id]
            return self._with_live_timing(current, self._eta_states.get(job_id))

    def _dispatch_next(self) -> None:
        with self._lock:
            while (
                not self._stop_event.is_set()
                and len(self._active_job_ids) < self.max_concurrent_jobs
                and self._pending_queue
            ):
                job_id = self._pending_queue.popleft()
                spec = self._pending_specs.pop(job_id, None)
                if spec is None:
                    continue
                rec = self._jobs.get(job_id)
                if rec is None or rec.status in ("succeeded", "failed"):
                    continue

                sha256 = str(spec["sha256"])
                job_type: JobType = spec["job_type"]
                audio_path = str(spec["audio_path"])
                cache_key: str | None = spec["cache_key"]
                opts: dict[str, Any] = dict(spec.get("options") or {})

                run_flags = {
                    "cancelled": threading.Event(),
                    "preempted": threading.Event(),
                    "paused_force": threading.Event(),
                }
                self._active_job_ids.add(job_id)
                self._active_specs[job_id] = spec
                self._run_flags[job_id] = run_flags

                now = time.time()
                state = self._eta_states.get(job_id)
                if state is not None:
                    state["last_eta_ts"] = now

                os.environ.setdefault("PYTHONUTF8", "1")
                os.environ.setdefault("PYTHONIOENCODING", "utf-8")

                control_dir = self._job_control_dir(job_id)
                (control_dir / "pause.flag").unlink(missing_ok=True)

                event_queue = self._mp_ctx.Queue()
                proc = self._mp_ctx.Process(
                    target=run_isolated_task,
                    args=(
                        job_type,
                        audio_path,
                        sha256,
                        str(self.cache.cache_dir),
                        self.ffmpeg_bin,
                        self.ffprobe_bin,
                        self.max_duration_seconds,
                        str(self.basic_pitch_onnx_path),
                        opts,
                        event_queue,
                        str(control_dir),
                    ),
                    daemon=False,
                )
                proc.start()
                self._processes[job_id] = proc

                monitor = threading.Thread(
                    target=self._monitor_worker,
                    args=(
                        job_id,
                        sha256,
                        job_type,
                        cache_key,
                        proc,
                        event_queue,
                        run_flags,
                    ),
                    daemon=True,
                    name=f"lamina-job-{job_id[:8]}",
                )
                self._threads[job_id] = monitor
                monitor.start()

    def _monitor_worker(
        self,
        job_id: str,
        sha256: str,
        job_type: JobType,
        cache_key: str | None,
        proc: Any,
        event_queue: Any,
        run_flags: dict[str, threading.Event],
    ) -> None:
        terminal_received = False
        cancelled_ev = run_flags["cancelled"]
        preempted_ev = run_flags["preempted"]
        paused_force_ev = run_flags["paused_force"]
        try:
            while not self._stop_event.is_set():
                if cancelled_ev.is_set() or preempted_ev.is_set() or paused_force_ev.is_set():
                    break
                try:
                    event_name, payload = event_queue.get(timeout=0.05)
                except std_queue.Empty:
                    if not proc.is_alive():
                        while not (
                            cancelled_ev.is_set()
                            or preempted_ev.is_set()
                            or paused_force_ev.is_set()
                        ):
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
                                        run_flags=run_flags,
                                    )
                                    or terminal_received
                                )
                            except std_queue.Empty:
                                break
                        break
                    continue

                if cancelled_ev.is_set() or preempted_ev.is_set() or paused_force_ev.is_set():
                    break
                terminal_received = (
                    self._apply_event(
                        job_id,
                        sha256,
                        job_type,
                        cache_key,
                        event_name,
                        payload,
                        run_flags=run_flags,
                    )
                    or terminal_received
                )
                if terminal_received:
                    break

            proc.join(timeout=5.0)
            if (
                not terminal_received
                and not cancelled_ev.is_set()
                and not preempted_ev.is_set()
                and not paused_force_ev.is_set()
                and not self._stop_event.is_set()
            ):
                exitcode = proc.exitcode
                self._update_job(
                    job_id,
                    status="failed",
                    stage="worker_crashed",
                    eta_seconds=None,
                    error=f"Worker process exited unexpectedly with code {exitcode}",
                    stderr=f"Process terminated without terminal event (exitcode={exitcode})",
                )
        except Exception as exc:
            if (
                not terminal_received
                and not cancelled_ev.is_set()
                and not preempted_ev.is_set()
                and not paused_force_ev.is_set()
            ):
                self._update_job(
                    job_id,
                    status="failed",
                    stage="worker_crashed",
                    eta_seconds=None,
                    error=f"Job monitor failed: {type(exc).__name__}: {exc}",
                    stderr=traceback.format_exc(),
                )
        finally:
            try:
                event_queue.close()
                event_queue.join_thread()
            except Exception:
                pass
            current_thread = threading.current_thread()
            with self._lock:
                if self._processes.get(job_id) is proc:
                    self._processes.pop(job_id, None)
                if self._threads.get(job_id) is current_thread:
                    self._threads.pop(job_id, None)
                if self._run_flags.get(job_id) is run_flags:
                    self._run_flags.pop(job_id, None)
                if not preempted_ev.is_set():
                    self._active_job_ids.discard(job_id)
                    self._active_specs.pop(job_id, None)
            self._dispatch_next()

    def _apply_event(
        self,
        job_id: str,
        sha256: str,
        job_type: JobType,
        cache_key: str | None,
        event_name: str,
        payload: dict[str, Any],
        run_flags: dict[str, threading.Event] | None = None,
    ) -> bool:
        if run_flags is not None and (
            run_flags["cancelled"].is_set()
            or run_flags["preempted"].is_set()
            or run_flags["paused_force"].is_set()
        ):
            return False
        if event_name == "started":
            now = time.time()
            with self._lock:
                state = self._eta_states.get(job_id)
                initial_eta = state.get("last_eta_sec") if state else None
                if state is not None:
                    state["last_eta_ts"] = now
            self._update_job(
                job_id,
                status="running",
                worker_pid=payload.get("worker_pid"),
                stage=payload.get("stage", "running"),
                progress=float(payload.get("progress", 5.0)),
                started_at=now,
                elapsed_seconds=0.0,
                eta_seconds=initial_eta,
            )
            return False

        if event_name == "progress":
            now = time.time()
            progress = float(payload.get("progress", 50.0))
            stage = str(payload.get("stage", "running"))
            done_units = payload.get("done_units")
            total_units = payload.get("total_units")
            post_seconds = float(payload.get("post_seconds") or 4.0)

            with self._lock:
                cur = self._jobs.get(job_id)
                base = (
                    (cur.started_at or cur.created_at) if cur is not None else now
                )
                elapsed = max(0.0, round(now - base, 1))
                state = self._eta_states.get(job_id)
                if state is None:
                    state = {
                        "initial_eta": cur.eta_seconds if cur else None,
                        "infer_start_ts": None,
                        "last_eta_sec": cur.eta_seconds if cur else None,
                        "last_eta_ts": now,
                        "calibrated": False,
                    }
                    self._eta_states[job_id] = state

                eta: float | None = state.get("last_eta_sec")
                if (
                    done_units is not None
                    and total_units is not None
                    and int(total_units) > 0
                ):
                    done_i = int(done_units)
                    total_i = int(total_units)
                    if done_i == 0:
                        if state["infer_start_ts"] is None:
                            state["infer_start_ts"] = now
                        if eta is not None:
                            dt = max(0.0, now - float(state.get("last_eta_ts") or now))
                            eta = max(1.0, round(float(eta) - dt, 1))
                            state["last_eta_sec"] = eta
                            state["last_eta_ts"] = now
                    else:
                        infer_start = float(state.get("infer_start_ts") or base)
                        infer_elapsed = max(0.2, now - infer_start)
                        avg_unit = infer_elapsed / done_i
                        raw_eta = avg_unit * max(0, total_i - done_i) + post_seconds
                        prev_eta = state.get("last_eta_sec")
                        if prev_eta is not None and float(prev_eta) > 0.0:
                            alpha = 0.5 if not state.get("calibrated") else 0.3
                            ema = alpha * raw_eta + (1.0 - alpha) * float(prev_eta)
                            if state.get("calibrated"):
                                ema = min(ema, float(prev_eta))
                            eta = max(1.0, round(ema, 1))
                        else:
                            eta = max(1.0, round(raw_eta, 1))
                        state["calibrated"] = True
                        state["last_eta_sec"] = eta
                        state["last_eta_ts"] = now
                elif stage in _POST_STAGES:
                    prev_eta = state.get("last_eta_sec")
                    if prev_eta is not None:
                        eta = max(1.0, round(min(float(prev_eta), post_seconds), 1))
                    else:
                        eta = max(1.0, round(post_seconds, 1))
                    state["last_eta_sec"] = eta
                    state["last_eta_ts"] = now
                elif eta is not None:
                    dt = max(0.0, now - float(state.get("last_eta_ts") or now))
                    eta = max(1.0, round(float(eta) - dt, 1))
                    state["last_eta_sec"] = eta
                    state["last_eta_ts"] = now

                next_done = int(done_units) if done_units is not None else (cur.done_units if cur else None)
                next_total = int(total_units) if total_units is not None else (cur.total_units if cur else None)

            self._update_job(
                job_id,
                status="running",
                stage=stage,
                progress=progress,
                elapsed_seconds=elapsed,
                eta_seconds=eta,
                done_units=next_done,
                total_units=next_total,
            )
            return False

        if event_name == "succeeded":
            result = payload.get("result") or {}
            if cache_key is not None:
                self.cache.save_job_result(sha256, cache_key, result)
            if job_type == "transcribe_midi" and "options_hash" in result:
                self.cache.save_latest_midi_hash(sha256, str(result["options_hash"]))
            with self._lock:
                cur = self._jobs.get(job_id)
                base = (
                    (cur.started_at or cur.created_at) if cur is not None else time.time()
                )
                self._eta_states.pop(job_id, None)
            self._update_job(
                job_id,
                status="succeeded",
                progress=100.0,
                stage="completed",
                worker_pid=payload.get("worker_pid"),
                elapsed_seconds=max(0.0, round(time.time() - base, 1)),
                eta_seconds=0.0,
                result=result,
            )
            return True

        if event_name == "paused":
            with self._lock:
                cur = self._jobs.get(job_id)
                base = (
                    (cur.started_at or cur.created_at) if cur is not None else time.time()
                )
                cur_progress = float(payload.get("progress") or (cur.progress if cur else 0.0))
                spec = self._active_specs.pop(job_id, None)
                if spec is not None:
                    self._paused_specs[job_id] = spec
                self._eta_states.pop(job_id, None)
            self._update_job(
                job_id,
                status="paused",
                stage="paused",
                progress=cur_progress,
                worker_pid=None,
                elapsed_seconds=max(0.0, round(time.time() - base, 1)),
                eta_seconds=None,
            )
            return True

        if event_name == "failed":
            with self._lock:
                cur = self._jobs.get(job_id)
                base = (
                    (cur.started_at or cur.created_at) if cur is not None else time.time()
                )
                self._eta_states.pop(job_id, None)
            self._update_job(
                job_id,
                status="failed",
                stage="failed",
                worker_pid=payload.get("worker_pid"),
                elapsed_seconds=max(0.0, round(time.time() - base, 1)),
                eta_seconds=None,
                error=payload.get("error"),
                stderr=payload.get("stderr"),
            )
            return True

        return False

    @staticmethod
    def _with_live_timing(
        record: JobRecord,
        eta_state: dict[str, Any] | None = None,
    ) -> JobRecord:
        if record.status != "running":
            return record
        now = time.time()
        base = record.started_at or record.created_at
        elapsed = max(0.0, round(now - base, 1))
        if eta_state is not None and eta_state.get("last_eta_sec") is not None:
            dt = max(0.0, now - float(eta_state.get("last_eta_ts") or now))
            eta: float | None = max(1.0, round(float(eta_state["last_eta_sec"]) - dt, 1))
        elif record.eta_seconds is not None:
            dt = max(0.0, now - record.updated_at)
            eta = max(1.0, round(float(record.eta_seconds) - dt, 1))
        else:
            eta = (
                max(1.0, round(elapsed * (100.0 - record.progress) / record.progress, 1))
                if 8.0 <= record.progress < 99.5 and elapsed >= 0.5
                else None
            )
        return record.model_copy(
            update={"elapsed_seconds": elapsed, "eta_seconds": eta}
        )

    def get_queue_position(self, job_id: str) -> int | None:
        with self._lock:
            try:
                return list(self._pending_queue).index(job_id) + 1
            except ValueError:
                return None

    def pause_job(self, job_id: str) -> JobRecord:
        proc: Any | None = None
        with self._lock:
            rec = self.get_job(job_id)
            if rec is None:
                raise JobNotFoundError(f"Job not found: {job_id}")
            if rec.status == "paused":
                return rec
            if rec.status not in ("queued", "running"):
                raise JobConflictError(
                    f"Job {job_id} cannot be paused from status={rec.status}"
                )

            if job_id in self._pending_specs:
                spec = self._pending_specs.pop(job_id, None)
                if spec is not None:
                    self._paused_specs[job_id] = spec
                try:
                    self._pending_queue.remove(job_id)
                except ValueError:
                    pass
                self._eta_states.pop(job_id, None)
                return self._update_job(
                    job_id,
                    status="paused",
                    stage="paused",
                    eta_seconds=None,
                )

            control_dir = self._job_control_dir(job_id)
            (control_dir / "pause.flag").write_text("pause\n", encoding="utf-8")

        # Wait briefly for worker to reach a chunk/stem boundary & emit clean "paused"
        deadline = time.time() + 2.0
        while time.time() < deadline:
            with self._lock:
                cur = self._jobs.get(job_id)
                if cur is not None and cur.status == "paused":
                    return cur
            time.sleep(0.05)

        with self._lock:
            cur = self._jobs.get(job_id)
            if cur is not None and cur.status != "running":
                return cur
            flags = self._run_flags.get(job_id)
            if flags is not None:
                flags["paused_force"].set()
            proc = self._processes.pop(job_id, None)
            self._active_job_ids.discard(job_id)
            spec = self._active_specs.pop(job_id, None)
            if spec is not None:
                self._paused_specs[job_id] = spec
            self._eta_states.pop(job_id, None)
            updated = self._update_job(
                job_id,
                status="paused",
                stage="paused",
                worker_pid=None,
                eta_seconds=None,
            )

        self._force_stop_process(proc, grace_timeout=0.4)

        self._dispatch_next()
        return updated

    @staticmethod
    def _force_stop_process(proc: Any, grace_timeout: float = 0.4) -> None:
        if proc is None:
            return
        try:
            if not proc.is_alive():
                proc.join(timeout=0.1)
                return
            proc.terminate()
            proc.join(timeout=grace_timeout)
            if proc.is_alive():
                proc.kill()
                proc.join(timeout=0.5)
        except Exception:
            pass

    def resume_job(self, job_id: str) -> JobRecord:
        with self._lock:
            rec = self.get_job(job_id)
            if rec is None:
                raise JobNotFoundError(f"Job not found: {job_id}")
            if rec.status in ("queued", "running"):
                return self._with_live_timing(rec, self._eta_states.get(job_id))
            if rec.status != "paused":
                raise JobConflictError(
                    f"Job {job_id} cannot be resumed from status={rec.status}"
                )

            control_dir = self._job_control_dir(job_id)
            (control_dir / "pause.flag").unlink(missing_ok=True)

            spec = self._paused_specs.pop(job_id, None)
            if spec is None:
                audio_path = self.cache.get_audio_path(rec.sha256)
                if audio_path is None:
                    raise JobConflictError(f"Audio missing for paused job {job_id}")
                default_opts: dict[str, Any] = {}
                if rec.job_type == "transcribe_midi":
                    default_opts = MidiCleanOptions().model_dump()
                elif rec.job_type == "separate_stems":
                    default_opts = {"engine": resolve_default_separation_engine()}
                spec = {
                    "sha256": rec.sha256,
                    "job_type": rec.job_type,
                    "audio_path": str(audio_path),
                    "cache_key": self._resolve_cache_key(rec.job_type, default_opts),
                    "options": default_opts,
                }

            initial_eta = self._init_eta_state(
                job_id, rec.sha256, rec.job_type, dict(spec.get("options") or {})
            )
            self._pending_specs[job_id] = spec
            self._pending_queue.append(job_id)
            self._update_job(
                job_id,
                status="queued",
                stage="queued",
                worker_pid=None,
                eta_seconds=initial_eta,
            )
            self._dispatch_next()
            current = self._jobs[job_id]
            return self._with_live_timing(current, self._eta_states.get(job_id))

    def cancel_job(self, job_id: str) -> JobRecord:
        proc: Any | None = None
        with self._lock:
            rec = self.get_job(job_id)
            if rec is None:
                raise JobNotFoundError(f"Job not found: {job_id}")
            if rec.status not in ("queued", "running", "paused"):
                raise JobConflictError(
                    f"Job {job_id} cannot be cancelled from status={rec.status}"
                )

            if rec.status == "paused" or job_id in self._paused_specs:
                self._paused_specs.pop(job_id, None)
                self._eta_states.pop(job_id, None)
                shutil.rmtree(self.jobs_dir / job_id, ignore_errors=True)
                return self._update_job(
                    job_id,
                    status="failed",
                    stage="cancelled",
                    eta_seconds=None,
                    error="Cancelled by user",
                )

            if job_id in self._pending_specs:
                self._pending_specs.pop(job_id, None)
                try:
                    self._pending_queue.remove(job_id)
                except ValueError:
                    pass
                self._eta_states.pop(job_id, None)
                updated = self._update_job(
                    job_id,
                    status="failed",
                    stage="cancelled",
                    eta_seconds=None,
                    error="Cancelled by user",
                )
                return updated

            flags = self._run_flags.get(job_id)
            if flags is not None:
                flags["cancelled"].set()
            proc = self._processes.pop(job_id, None)
            self._active_job_ids.discard(job_id)
            self._active_specs.pop(job_id, None)
            self._eta_states.pop(job_id, None)
            updated = self._update_job(
                job_id,
                status="failed",
                stage="cancelled",
                worker_pid=None,
                eta_seconds=None,
                error="Cancelled by user",
            )

        shutil.rmtree(self.jobs_dir / job_id, ignore_errors=True)
        self._force_stop_process(proc, grace_timeout=0.4)

        self._dispatch_next()
        return updated

    def prioritize_job(self, job_id: str) -> JobRecord:
        preempt_proc: Any | None = None
        with self._lock:
            rec = self.get_job(job_id)
            if rec is None:
                raise JobNotFoundError(f"Job not found: {job_id}")
            if rec.status == "running":
                return self._with_live_timing(rec, self._eta_states.get(job_id))
            if rec.status != "queued" or job_id not in self._pending_specs:
                raise JobConflictError(
                    f"Job {job_id} cannot be prioritized from status={rec.status}"
                )

            try:
                self._pending_queue.remove(job_id)
            except ValueError:
                pass
            self._pending_queue.appendleft(job_id)

            if len(self._active_job_ids) >= self.max_concurrent_jobs:
                running_id = next(iter(self._active_job_ids))
                flags = self._run_flags.get(running_id)
                if flags is not None:
                    flags["preempted"].set()
                preempt_proc = self._processes.get(running_id)
                self._active_job_ids.discard(running_id)
                running_spec = self._active_specs.pop(running_id, None)
                if running_spec is not None:
                    self._pending_specs[running_id] = running_spec
                    # Re-queue preempted job directly behind the prioritized job
                    self._pending_queue.popleft()
                    self._pending_queue.appendleft(running_id)
                    self._pending_queue.appendleft(job_id)
                    reinit_eta = self._init_eta_state(
                        running_id,
                        str(running_spec["sha256"]),
                        running_spec["job_type"],
                        dict(running_spec.get("options") or {}),
                    )
                    self._update_job(
                        running_id,
                        status="queued",
                        stage="queued",
                        progress=0.0,
                        worker_pid=None,
                        started_at=None,
                        elapsed_seconds=0.0,
                        done_units=None,
                        total_units=None,
                        eta_seconds=reinit_eta,
                    )

            self._dispatch_next()
            updated = self._jobs[job_id]
            live_updated = self._with_live_timing(updated, self._eta_states.get(job_id))

        self._force_stop_process(preempt_proc, grace_timeout=0.4)

        return live_updated

    def get_track_job_snapshot(
        self, sha256: str
    ) -> tuple[JobRecord | None, int | None]:
        with self._lock:
            candidates = [
                rec for rec in self._jobs.values() if rec.sha256 == sha256
            ]
            if not candidates:
                return None, None

            running = [
                self._with_live_timing(rec, self._eta_states.get(rec.job_id))
                for rec in candidates
                if rec.status == "running"
            ]
            if running:
                running.sort(key=lambda r: r.updated_at, reverse=True)
                return running[0], None

            queued = [rec for rec in candidates if rec.status == "queued"]
            paused = [rec for rec in candidates if rec.status == "paused"]
            if paused:
                paused.sort(key=lambda r: r.updated_at, reverse=True)
                return paused[0], None

            if queued:
                queued.sort(
                    key=lambda r: (
                        self.get_queue_position(r.job_id) or 999999,
                        r.created_at,
                    )
                )
                chosen = queued[0]
                return chosen, self.get_queue_position(chosen.job_id)

            latest = max(candidates, key=lambda r: r.updated_at)
            if latest.status == "failed":
                return latest, None
            return None, None

    def get_active_jobs_for_sha(
        self, sha256: str
    ) -> tuple[JobRecord | None, JobRecord | None]:
        with self._lock:
            sep_job: JobRecord | None = None
            midi_job: JobRecord | None = None
            matching = [
                rec
                for rec in self._jobs.values()
                if rec.sha256 == sha256 and rec.status in ("running", "queued", "paused")
            ]
            matching.sort(key=lambda r: r.updated_at, reverse=True)
            for rec in matching:
                live = self._with_live_timing(rec, self._eta_states.get(rec.job_id))
                if rec.job_type == "separate_stems" and sep_job is None:
                    sep_job = live
                elif rec.job_type == "transcribe_midi" and midi_job is None:
                    midi_job = live
            return sep_job, midi_job

    def get_job(self, job_id: str) -> JobRecord | None:
        with self._lock:
            if job_id in self._jobs:
                rec = self._jobs[job_id]
                if (
                    rec.status in ("queued", "running")
                    and job_id not in self._processes
                    and job_id not in self._threads
                    and job_id not in self._eta_states
                    and job_id not in self._pending_specs
                ):
                    rec = self._update_job(
                        job_id,
                        status="failed",
                        stage="worker_crashed",
                        eta_seconds=None,
                        error="Worker process stopped before completing. Please retry.",
                    )
                return self._with_live_timing(rec, self._eta_states.get(job_id))
        path = self._job_path(job_id)
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        rec = JobRecord.model_validate(data)
        if rec.status in ("queued", "running"):
            rec = rec.model_copy(
                update={
                    "status": "failed",
                    "stage": "worker_crashed",
                    "eta_seconds": None,
                    "error": "Worker process is no longer active (server restarted). Please retry.",
                    "updated_at": time.time(),
                }
            )
            with self._lock:
                self._jobs[job_id] = rec
                write_json_atomic(path, rec.model_dump())
            return rec
        return self._with_live_timing(rec)

    def update_job_result(
        self, job_id: str, result: dict[str, Any]
    ) -> JobRecord | None:
        record = self.get_job(job_id)
        if record is None:
            return None
        with self._lock:
            updated = record.model_copy(
                update={"result": result, "updated_at": time.time()}
            )
            self._jobs[job_id] = updated
            write_json_atomic(self._job_path(job_id), updated.model_dump())
            return updated

    def list_jobs(self) -> list[JobRecord]:
        with self._lock:
            records_by_id = dict(self._jobs)
        for path in self.jobs_dir.glob("*.json"):
            job_id = path.stem
            if job_id not in records_by_id:
                data = json.loads(path.read_text(encoding="utf-8"))
                records_by_id[job_id] = JobRecord.model_validate(data)
        return sorted(records_by_id.values(), key=lambda r: r.created_at, reverse=True)

    def ensure_cached_midi_job(
        self,
        sha256: str,
        midi_result: dict[str, Any],
    ) -> JobRecord:
        options_hash = str(midi_result.get("options_hash") or "")
        for existing in self.list_jobs():
            if (
                existing.sha256 == sha256
                and existing.job_type == "transcribe_midi"
                and existing.status == "succeeded"
                and isinstance(existing.result, dict)
                and str(existing.result.get("options_hash") or "") == options_hash
            ):
                return existing

        now = time.time()
        record = JobRecord(
            job_id=uuid.uuid4().hex,
            sha256=sha256,
            job_type="transcribe_midi",
            status="succeeded",
            progress=100.0,
            stage="cache_hit",
            cached=True,
            worker_pid=None,
            created_at=now,
            updated_at=now,
            started_at=now,
            elapsed_seconds=0.0,
            eta_seconds=0.0,
            result=midi_result,
        )
        self._save_job(record)
        return record

    def has_active_job_for_sha(self, sha256: str) -> bool:
        with self._lock:
            for jid in self._active_job_ids:
                rec = self._jobs.get(jid)
                if rec is not None and rec.sha256 == sha256:
                    return True
            for spec in self._pending_specs.values():
                if spec.get("sha256") == sha256:
                    return True
        for job in self.list_jobs():
            if job.sha256 == sha256 and job.status in ("queued", "running"):
                return True
        return False

    def delete_jobs_for_sha(self, sha256: str) -> int:
        removed = 0
        with self._lock:
            matching_ids = [
                jid for jid, rec in self._jobs.items() if rec.sha256 == sha256
            ]
            for jid in matching_ids:
                self._jobs.pop(jid, None)
                self._eta_states.pop(jid, None)
                self._pending_specs.pop(jid, None)
                self._active_specs.pop(jid, None)
                self._paused_specs.pop(jid, None)
                self._active_job_ids.discard(jid)
                shutil.rmtree(self.jobs_dir / jid, ignore_errors=True)
                try:
                    self._pending_queue.remove(jid)
                except ValueError:
                    pass
            for path in list(self.jobs_dir.glob("*.json")):
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if data.get("sha256") == sha256:
                    path.unlink(missing_ok=True)
                    removed += 1
        return max(removed, len(matching_ids))

    def shutdown(self) -> None:
        self._stop_event.set()
        with self._lock:
            self._pending_queue.clear()
            self._pending_specs.clear()
            for flags in self._run_flags.values():
                flags["cancelled"].set()
            procs = list(self._processes.values())
            threads = list(self._threads.values())

        for proc in procs:
            self._force_stop_process(proc, grace_timeout=0.5)

        for thread in threads:
            thread.join(timeout=2.0)
