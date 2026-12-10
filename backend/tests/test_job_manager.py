from __future__ import annotations

import os
import time
import wave
from pathlib import Path

from app.config import Settings
from app.schemas import JobRecord
from app.services.audio_metadata import probe_audio_metadata
from app.services.cache import CacheManager, compute_sha256_file
from app.services.job_manager import JobManager


def _seed_wav(
    cache: CacheManager,
    uploads_dir: Path,
    name: str,
    n_frames: int = 44100,
) -> str:
    wav_path = uploads_dir / name
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(44100)
        wf.writeframes(b"\x00" * (n_frames * 2 * 2))
    sha256 = compute_sha256_file(wav_path)
    meta = probe_audio_metadata(wav_path)
    cache.save_upload(sha256, wav_path, ".wav", name, meta)
    return sha256


def _wait_terminal(manager: JobManager, job_id: str, timeout: float = 10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = manager.get_job(job_id)
        assert job is not None
        if job.status in ("succeeded", "failed"):
            return job
        time.sleep(0.05)
    raise TimeoutError(f"Job {job_id} did not finish within {timeout}s")


def test_job_manager_isolated_worker_and_cache_hit(
    tmp_settings: Settings, sample_wav_path: Path
) -> None:
    cache = CacheManager(tmp_settings.cache_dir)
    temp_copy = tmp_settings.uploads_dir / "worker_test.wav"
    temp_copy.write_bytes(sample_wav_path.read_bytes())
    sha256 = compute_sha256_file(temp_copy)
    meta = probe_audio_metadata(temp_copy)
    cache.save_upload(sha256, temp_copy, ".wav", "worker_test.wav", meta)

    manager = JobManager(
        cache=cache,
        jobs_dir=tmp_settings.jobs_dir,
        ffprobe_bin=tmp_settings.ffprobe_bin,
        max_duration_seconds=tmp_settings.max_duration_seconds,
    )
    try:
        job1 = manager.submit_job(sha256=sha256, job_type="analyze_metadata")
        done1 = _wait_terminal(manager, job1.job_id)

        assert done1.status == "succeeded"
        assert done1.progress == 100.0
        assert done1.cached is False
        assert done1.worker_pid is not None
        assert done1.worker_pid != os.getpid()
        assert done1.result is not None
        assert done1.result["worker_pid"] == done1.worker_pid
        assert (tmp_settings.jobs_dir / f"{job1.job_id}.json").exists()

        # Second call hits SHA-256 cache without spawning a worker
        job2 = manager.submit_job(sha256=sha256, job_type="analyze_metadata")
        assert job2.status == "succeeded"
        assert job2.cached is True
        assert job2.stage == "cache_hit"
        assert job2.worker_pid is None

        # Force bypasses cache and runs a fresh worker process
        job3 = manager.submit_job(sha256=sha256, job_type="analyze_metadata", force=True)
        done3 = _wait_terminal(manager, job3.job_id)
        assert done3.status == "succeeded"
        assert done3.cached is False
        assert done3.worker_pid is not None
        assert done3.worker_pid != os.getpid()
    finally:
        manager.shutdown()


def test_job_manager_preserves_real_error_and_stderr(
    tmp_settings: Settings, sample_wav_path: Path
) -> None:
    cache = CacheManager(tmp_settings.cache_dir)
    temp_copy = tmp_settings.uploads_dir / "err_test.wav"
    temp_copy.write_bytes(sample_wav_path.read_bytes())
    sha256 = compute_sha256_file(temp_copy)
    meta = probe_audio_metadata(temp_copy)
    cache.save_upload(sha256, temp_copy, ".wav", "err_test.wav", meta)

    manager = JobManager(
        cache=cache,
        jobs_dir=tmp_settings.jobs_dir,
        ffprobe_bin=tmp_settings.ffprobe_bin,
        max_duration_seconds=tmp_settings.max_duration_seconds,
    )
    try:
        job = manager.submit_job(
            sha256=sha256,
            job_type="echo_check",
            options={"simulate_error": True},
        )
        done = _wait_terminal(manager, job.job_id)
        assert done.status == "failed"
        assert done.error is not None and "Simulated worker failure" in done.error
        assert done.stderr is not None and "RuntimeError" in done.stderr
    finally:
        manager.shutdown()


def test_job_record_live_eta_calculation() -> None:
    now = time.time()
    rec = JobRecord(
        job_id="eta1",
        sha256="a" * 64,
        job_type="separate_stems",
        status="running",
        progress=50.0,
        stage="separating_stems",
        cached=False,
        created_at=now - 10.0,
        updated_at=now - 0.5,
        started_at=now - 10.0,
    )
    live = JobManager._with_live_timing(rec)
    assert live.elapsed_seconds >= 9.5
    assert live.eta_seconds is not None and 8.0 <= live.eta_seconds <= 12.0


def test_chunk_measured_eta_heuristic_ema_and_monotonic_clamp(
    tmp_settings: Settings, sample_wav_path: Path
) -> None:
    cache = CacheManager(tmp_settings.cache_dir)
    temp_copy = tmp_settings.uploads_dir / "eta_track.wav"
    temp_copy.write_bytes(sample_wav_path.read_bytes())
    sha256 = compute_sha256_file(temp_copy)
    meta = probe_audio_metadata(temp_copy).model_copy(update={"duration_seconds": 100.0})
    cache.save_upload(sha256, temp_copy, ".wav", "eta_track.wav", meta)

    manager = JobManager(
        cache=cache,
        jobs_dir=tmp_settings.jobs_dir,
        ffprobe_bin=tmp_settings.ffprobe_bin,
        max_duration_seconds=tmp_settings.max_duration_seconds,
    )
    try:
        job_id = "eta_chunk_job"
        now = time.time()
        rec = JobRecord(
            job_id=job_id,
            sha256=sha256,
            job_type="separate_stems",
            status="queued",
            progress=0.0,
            stage="queued",
            cached=False,
            created_at=now,
            updated_at=now,
        )
        manager._save_job(rec)
        manager._init_eta_state(job_id, sha256, "separate_stems", {})

        manager._apply_event(
            job_id,
            sha256,
            "separate_stems",
            None,
            "started",
            {"worker_pid": 9999, "stage": "worker_started", "progress": 5.0},
        )
        j0 = manager.get_job(job_id)
        assert j0 is not None
        # Heuristic for 100s song: ~ 100 * 0.42 + 6 = 48s
        assert j0.eta_seconds is not None and 40.0 <= j0.eta_seconds <= 52.0

        # Enter inference at done_units=0 / total_units=4
        manager._apply_event(
            job_id,
            sha256,
            "separate_stems",
            None,
            "progress",
            {
                "progress": 35.0,
                "stage": "separating_stems",
                "done_units": 0,
                "total_units": 4,
                "post_seconds": 4.0,
            },
        )
        # Simulate 5s elapsed for chunk 1
        manager._eta_states[job_id]["infer_start_ts"] = time.time() - 5.0
        manager._apply_event(
            job_id,
            sha256,
            "separate_stems",
            None,
            "progress",
            {
                "progress": 47.0,
                "stage": "separating_stems",
                "done_units": 1,
                "total_units": 4,
                "post_seconds": 4.0,
            },
        )
        j1 = manager.get_job(job_id)
        assert j1 is not None and j1.done_units == 1 and j1.total_units == 4
        assert j1.eta_seconds is not None
        eta_after_1 = j1.eta_seconds

        # Simulate temporary slow jitter (total 20s at done_units=2 -> avg=10s, rem=24s)
        # EMA + non-increasing clamp prevents jarring upward spike above calibrated eta_after_1
        manager._eta_states[job_id]["infer_start_ts"] = time.time() - 20.0
        manager._apply_event(
            job_id,
            sha256,
            "separate_stems",
            None,
            "progress",
            {
                "progress": 59.0,
                "stage": "separating_stems",
                "done_units": 2,
                "total_units": 4,
                "post_seconds": 4.0,
            },
        )
        j2 = manager.get_job(job_id)
        assert j2 is not None and j2.eta_seconds is not None
        assert j2.eta_seconds <= eta_after_1
    finally:
        manager.shutdown()


def test_single_active_job_queue_and_auto_promotion(tmp_settings: Settings) -> None:
    cache = CacheManager(tmp_settings.cache_dir)
    sha1 = _seed_wav(cache, tmp_settings.uploads_dir, "q1.wav", n_frames=44100)
    sha2 = _seed_wav(cache, tmp_settings.uploads_dir, "q2.wav", n_frames=44200)

    manager = JobManager(
        cache=cache,
        jobs_dir=tmp_settings.jobs_dir,
        ffprobe_bin=tmp_settings.ffprobe_bin,
        max_duration_seconds=tmp_settings.max_duration_seconds,
        max_concurrent_jobs=1,
    )
    try:
        job1 = manager.submit_job(
            sha256=sha1,
            job_type="echo_check",
            force=True,
            options={"sleep_seconds": 0.9, "tag": "a"},
        )
        job2 = manager.submit_job(
            sha256=sha2,
            job_type="echo_check",
            force=True,
            options={"sleep_seconds": 0.3, "tag": "b"},
        )

        # job2 must wait in FIFO queue while job1 is the sole active job
        live2 = manager.get_job(job2.job_id)
        assert live2 is not None
        assert live2.status == "queued"
        assert manager.get_queue_position(job2.job_id) == 1
        assert job1.job_id in manager._active_job_ids
        assert len(manager._active_job_ids) == 1

        done1 = _wait_terminal(manager, job1.job_id, timeout=15.0)
        done2 = _wait_terminal(manager, job2.job_id, timeout=15.0)
        assert done1.status == "succeeded"
        assert done2.status == "succeeded"
        assert done2.started_at is not None
        assert done2.started_at >= done1.updated_at - 0.25
        assert manager.get_queue_position(job2.job_id) is None
    finally:
        manager.shutdown()


def test_duplicate_active_job_deduplication(tmp_settings: Settings) -> None:
    cache = CacheManager(tmp_settings.cache_dir)
    sha1 = _seed_wav(cache, tmp_settings.uploads_dir, "dedup.wav", n_frames=44300)

    manager = JobManager(
        cache=cache,
        jobs_dir=tmp_settings.jobs_dir,
        ffprobe_bin=tmp_settings.ffprobe_bin,
        max_duration_seconds=tmp_settings.max_duration_seconds,
        max_concurrent_jobs=1,
    )
    try:
        job1 = manager.submit_job(
            sha256=sha1,
            job_type="echo_check",
            options={"sleep_seconds": 0.6, "tag": "dedup"},
        )
        job2 = manager.submit_job(
            sha256=sha1,
            job_type="echo_check",
            force=False,
            options={"sleep_seconds": 0.6, "tag": "dedup"},
        )
        assert job2.job_id == job1.job_id
        assert len(manager._active_job_ids) == 1
        assert len(manager._pending_queue) == 0

        done = _wait_terminal(manager, job1.job_id, timeout=15.0)
        assert done.status == "succeeded"
    finally:
        manager.shutdown()


def test_cancel_queued_and_running_jobs(tmp_settings: Settings) -> None:
    cache = CacheManager(tmp_settings.cache_dir)
    sha1 = _seed_wav(cache, tmp_settings.uploads_dir, "c1.wav", n_frames=44400)
    sha2 = _seed_wav(cache, tmp_settings.uploads_dir, "c2.wav", n_frames=44500)
    sha3 = _seed_wav(cache, tmp_settings.uploads_dir, "c3.wav", n_frames=44600)

    manager = JobManager(
        cache=cache,
        jobs_dir=tmp_settings.jobs_dir,
        ffprobe_bin=tmp_settings.ffprobe_bin,
        max_duration_seconds=tmp_settings.max_duration_seconds,
        max_concurrent_jobs=1,
    )
    try:
        job1 = manager.submit_job(
            sha256=sha1,
            job_type="echo_check",
            force=True,
            options={"sleep_seconds": 5.0, "tag": "c1"},
        )
        job2 = manager.submit_job(
            sha256=sha2,
            job_type="echo_check",
            force=True,
            options={"sleep_seconds": 5.0, "tag": "c2"},
        )
        job3 = manager.submit_job(
            sha256=sha3,
            job_type="echo_check",
            force=True,
            options={"sleep_seconds": 0.1, "tag": "c3"},
        )

        assert manager.get_queue_position(job2.job_id) == 1
        assert manager.get_queue_position(job3.job_id) == 2

        cancelled2 = manager.cancel_job(job2.job_id)
        assert cancelled2.status == "failed"
        assert cancelled2.stage == "cancelled"
        assert cancelled2.eta_seconds is None
        assert manager.get_queue_position(job3.job_id) == 1

        cancelled1 = manager.cancel_job(job1.job_id)
        assert cancelled1.status == "failed"
        assert cancelled1.stage == "cancelled"
        assert cancelled1.eta_seconds is None

        done3 = _wait_terminal(manager, job3.job_id, timeout=15.0)
        assert done3.status == "succeeded"

        # Verify cancelled jobs stay cancelled (not overwritten by worker_crashed)
        time.sleep(0.2)
        after1 = manager.get_job(job1.job_id)
        assert after1 is not None and after1.stage == "cancelled"
    finally:
        manager.shutdown()


def test_prioritize_queued_job_preempts_running_job(tmp_settings: Settings) -> None:
    cache = CacheManager(tmp_settings.cache_dir)
    sha1 = _seed_wav(cache, tmp_settings.uploads_dir, "p1.wav", n_frames=44700)
    sha2 = _seed_wav(cache, tmp_settings.uploads_dir, "p2.wav", n_frames=44800)

    manager = JobManager(
        cache=cache,
        jobs_dir=tmp_settings.jobs_dir,
        ffprobe_bin=tmp_settings.ffprobe_bin,
        max_duration_seconds=tmp_settings.max_duration_seconds,
        max_concurrent_jobs=1,
    )
    try:
        job1 = manager.submit_job(
            sha256=sha1,
            job_type="echo_check",
            force=True,
            options={"sleep_seconds": 1.2, "tag": "slow"},
        )
        job2 = manager.submit_job(
            sha256=sha2,
            job_type="echo_check",
            force=True,
            options={"sleep_seconds": 0.2, "tag": "fast"},
        )

        # Wait briefly until job1's spawned worker starts running
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            cur1 = manager.get_job(job1.job_id)
            if cur1 is not None and cur1.status == "running":
                break
            time.sleep(0.05)

        prioritized = manager.prioritize_job(job2.job_id)
        assert prioritized.job_id == job2.job_id
        assert job2.job_id in manager._active_job_ids

        # job1 must have been paused back to queued (not failed)
        paused1 = manager.get_job(job1.job_id)
        assert paused1 is not None
        assert paused1.status == "queued"

        done2 = _wait_terminal(manager, job2.job_id, timeout=15.0)
        done1 = _wait_terminal(manager, job1.job_id, timeout=15.0)
        assert done2.status == "succeeded"
        assert done1.status == "succeeded"
        assert done2.updated_at < done1.updated_at
    finally:
        manager.shutdown()
