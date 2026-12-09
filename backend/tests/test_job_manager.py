from __future__ import annotations

import os
import time
from pathlib import Path

from app.config import Settings
from app.services.audio_metadata import probe_audio_metadata
from app.services.cache import CacheManager, compute_sha256_file
from app.services.job_manager import JobManager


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
