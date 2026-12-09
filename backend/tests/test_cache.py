from __future__ import annotations

import hashlib
from pathlib import Path

from app.config import Settings
from app.schemas import AudioMetadata
from app.services.cache import CacheManager, compute_sha256_file


def test_compute_sha256_matches_hashlib(sample_wav_path: Path) -> None:
    expected = hashlib.sha256(sample_wav_path.read_bytes()).hexdigest()
    first = compute_sha256_file(sample_wav_path)
    second = compute_sha256_file(sample_wav_path)
    assert first == expected
    assert second == expected


def test_cache_save_and_get_upload(tmp_settings: Settings, sample_wav_path: Path) -> None:
    cache = CacheManager(tmp_settings.cache_dir)
    temp_copy = tmp_settings.uploads_dir / "temp_upload.wav"
    temp_copy.write_bytes(sample_wav_path.read_bytes())

    sha256 = compute_sha256_file(temp_copy)
    metadata = AudioMetadata(
        format="wav",
        duration_seconds=1.0,
        sample_rate=44100,
        channels=2,
        file_size_bytes=temp_copy.stat().st_size,
        extractor="soundfile",
        probe_ms=1.2,
    )

    assert not cache.has_upload(sha256)
    record = cache.save_upload(
        sha256=sha256,
        temp_file=temp_copy,
        extension=".wav",
        filename="sample.wav",
        metadata=metadata,
    )

    assert cache.has_upload(sha256)
    loaded = cache.get_upload(sha256)
    assert loaded is not None
    assert loaded.sha256 == sha256
    assert loaded.filename == "sample.wav"
    assert loaded.metadata.sample_rate == 44100
    assert record.sha256 == sha256
    stored_audio = cache.get_audio_path(sha256)
    assert stored_audio is not None and stored_audio.exists()


def test_cache_job_result_miss_and_hit(tmp_settings: Settings) -> None:
    cache = CacheManager(tmp_settings.cache_dir)
    sha256 = "a" * 64
    assert cache.get_job_result(sha256, "analyze_metadata") is None

    payload = {"sample_rate": 44100, "worker_pid": 12345}
    cache.save_job_result(sha256, "analyze_metadata", payload)
    loaded = cache.get_job_result(sha256, "analyze_metadata")
    assert loaded == payload
