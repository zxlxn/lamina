from __future__ import annotations

import os
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def test_health_endpoint(client: TestClient) -> None:
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "service": "lamina", "milestone": "M4"}


def test_upload_wav_and_cache_dedup(client: TestClient, sample_wav_path: Path) -> None:
    with sample_wav_path.open("rb") as f:
        resp1 = client.post("/api/uploads", files={"file": ("track.wav", f, "audio/wav")})
    assert resp1.status_code == 200, resp1.text
    data1 = resp1.json()
    assert data1["cached"] is False
    assert data1["metadata"]["extractor"] == "soundfile"
    assert data1["metadata"]["sample_rate"] == 44100

    with sample_wav_path.open("rb") as f:
        resp2 = client.post("/api/uploads", files={"file": ("track_copy.wav", f, "audio/wav")})
    assert resp2.status_code == 200, resp2.text
    data2 = resp2.json()
    assert data2["sha256"] == data1["sha256"]
    assert data2["cached"] is True


def test_upload_mp3_uses_ffprobe(client: TestClient, sample_mp3_path: Path) -> None:
    with sample_mp3_path.open("rb") as f:
        resp = client.post("/api/uploads", files={"file": ("song.mp3", f, "audio/mpeg")})
    assert resp.status_code == 200, resp.text
    assert resp.json()["metadata"]["extractor"] == "ffprobe"


def test_upload_rejections(
    client: TestClient,
    tmp_path: Path,
    long_audio_path: Path,
    corrupt_wav_path: Path,
) -> None:
    # Unsupported extension
    resp_txt = client.post(
        "/api/uploads",
        files={"file": ("readme.txt", b"plain text", "text/plain")},
    )
    assert resp_txt.status_code == 400

    # Empty file
    resp_empty = client.post(
        "/api/uploads",
        files={"file": ("empty.wav", b"", "audio/wav")},
    )
    assert resp_empty.status_code == 400

    # Corrupt audio
    with corrupt_wav_path.open("rb") as f:
        resp_corrupt = client.post(
            "/api/uploads",
            files={"file": ("broken.wav", f, "audio/wav")},
        )
    assert resp_corrupt.status_code == 400

    # >10 minutes duration
    with long_audio_path.open("rb") as f:
        resp_long = client.post(
            "/api/uploads",
            files={"file": ("too_long.flac", f, "audio/flac")},
        )
    assert resp_long.status_code == 400


def test_upload_exceeding_max_bytes_returns_413_and_cleans_tmp(
    tmp_path: Path, sample_wav_path: Path
) -> None:
    small_settings = Settings(tmp_dir=tmp_path / "small_tmp", max_upload_bytes=1024)
    small_settings.ensure_dirs()
    app = create_app(small_settings)
    with TestClient(app) as small_client:
        with sample_wav_path.open("rb") as f:
            resp = small_client.post(
                "/api/uploads",
                files={"file": ("big.wav", f, "audio/wav")},
            )
    assert resp.status_code == 413
    assert list(small_settings.uploads_dir.iterdir()) == []


def test_jobs_api_lifecycle_and_cache(client: TestClient, sample_wav_path: Path) -> None:
    # Unknown sha256 -> 404
    missing = client.post(
        "/api/jobs",
        json={"sha256": "0" * 64, "job_type": "analyze_metadata"},
    )
    assert missing.status_code == 404

    with sample_wav_path.open("rb") as f:
        upload_resp = client.post("/api/uploads", files={"file": ("song.wav", f, "audio/wav")})
    assert upload_resp.status_code == 200
    sha256 = upload_resp.json()["sha256"]

    create_resp = client.post(
        "/api/jobs",
        json={"sha256": sha256, "job_type": "analyze_metadata"},
    )
    assert create_resp.status_code == 202
    job_id = create_resp.json()["job_id"]

    deadline = time.monotonic() + 10.0
    final_job = None
    while time.monotonic() < deadline:
        poll = client.get(f"/api/jobs/{job_id}")
        assert poll.status_code == 200
        body = poll.json()
        if body["status"] in ("succeeded", "failed"):
            final_job = body
            break
        time.sleep(0.05)

    assert final_job is not None
    assert final_job["status"] == "succeeded"
    assert final_job["worker_pid"] != os.getpid()
    assert final_job["cached"] is False

    # Second submit should hit SHA-256 cache immediately
    cached_resp = client.post(
        "/api/jobs",
        json={"sha256": sha256, "job_type": "analyze_metadata"},
    )
    assert cached_resp.status_code == 202
    cached_body = cached_resp.json()
    assert cached_body["cached"] is True
    assert cached_body["status"] == "succeeded"

    # List endpoint includes jobs
    list_resp = client.get("/api/jobs")
    assert list_resp.status_code == 200
    assert len(list_resp.json()) >= 2


def test_separate_stems_job_lifecycle_with_mock_engine_and_cache(
    client: TestClient,
    sample_wav_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("LAMINA_MOCK_SEPARATION", "1")

    with sample_wav_path.open("rb") as f:
        upload_resp = client.post("/api/uploads", files={"file": ("band.wav", f, "audio/wav")})
    assert upload_resp.status_code == 200
    sha256 = upload_resp.json()["sha256"]

    create_resp = client.post(
        "/api/jobs",
        json={
            "sha256": sha256,
            "job_type": "separate_stems",
            "options": {"engine": "htdemucs_6s"},
        },
    )
    assert create_resp.status_code == 202
    job_id = create_resp.json()["job_id"]

    deadline = time.monotonic() + 30.0
    final_job = None
    while time.monotonic() < deadline:
        poll = client.get(f"/api/jobs/{job_id}")
        assert poll.status_code == 200
        body = poll.json()
        if body["status"] in ("succeeded", "failed"):
            final_job = body
            break
        time.sleep(0.05)

    assert final_job is not None
    assert final_job["status"] == "succeeded", final_job
    assert final_job["worker_pid"] != os.getpid()
    assert final_job["cached"] is False

    result = final_job["result"]
    assert result["engine"] == "htdemucs_6s"
    assert isinstance(result["bpm"], float)
    assert isinstance(result["key_label"], str) and result["key_label"] != ""
    assert set(result["stems"].keys()) == {
        "vocals",
        "drums",
        "bass",
        "guitar",
        "piano",
        "other",
    }
    assert set(result["peaks"].keys()) == set(result["stems"].keys())
    for stem_peaks in result["peaks"].values():
        assert len(stem_peaks) > 0
        assert all(0.0 <= v <= 1.0 for v in stem_peaks)

    # Second submit with same sha256 & engine hits SHA-256 cache immediately
    cached_resp = client.post(
        "/api/jobs",
        json={
            "sha256": sha256,
            "job_type": "separate_stems",
            "options": {"engine": "htdemucs_6s"},
        },
    )
    assert cached_resp.status_code == 202
    cached_body = cached_resp.json()
    assert cached_body["cached"] is True
    assert cached_body["status"] == "succeeded"
    assert cached_body["stage"] == "cache_hit"


def test_cors_allows_tauri_and_dev_origins(client: TestClient) -> None:
    allowed_origins = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "tauri://localhost",
        "http://tauri.localhost",
        "https://tauri.localhost",
    ]
    for origin in allowed_origins:
        preflight = client.options(
            "/api/health",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
            },
        )
        assert preflight.status_code == 200, (origin, preflight.text)
        assert preflight.headers.get("access-control-allow-origin") == origin

        get_resp = client.get("/api/health", headers={"Origin": origin})
        assert get_resp.status_code == 200
        assert get_resp.headers.get("access-control-allow-origin") == origin

    blocked_resp = client.get(
        "/api/health",
        headers={"Origin": "https://evil.example"},
    )
    assert blocked_resp.status_code == 200
    assert "access-control-allow-origin" not in blocked_resp.headers
