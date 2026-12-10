from __future__ import annotations

import json
import shutil
import subprocess
import urllib.parse
import wave
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from app.config import Settings
from app.schemas import AudioMetadata, STEM_NAMES
from app.services.audio_export import build_content_disposition
from app.services.cache import CacheManager, compute_sha256_file


def _write_tone_wav(path: Path, freq_hz: float) -> None:
    sr = 44100
    t = np.linspace(0.0, 0.5, int(sr * 0.5), endpoint=False)
    mono = 0.2 * np.sin(2.0 * np.pi * freq_hz * t)
    stereo = np.stack([mono, mono], axis=1)
    pcm = np.clip(stereo * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _seed_stems_in_cache(settings: Settings, tmp_path: Path, filename: str) -> str:
    cache = CacheManager(settings.cache_dir)
    src = tmp_path / "src.wav"
    _write_tone_wav(src, 440.0)
    sha256 = compute_sha256_file(src)
    meta = AudioMetadata(
        format="wav",
        duration_seconds=0.5,
        sample_rate=44100,
        channels=2,
        file_size_bytes=src.stat().st_size,
        extractor="soundfile",
        probe_ms=1.0,
    )
    cache.save_upload(sha256, src, ".wav", filename, meta)

    stems_dir = cache.get_stems_dir(sha256, "htdemucs_6s")
    stems_dir.mkdir(parents=True, exist_ok=True)
    for idx, stem in enumerate(STEM_NAMES):
        _write_tone_wav(stems_dir / f"{stem}.wav", 220.0 + idx * 55.0)
    return sha256


def test_build_content_disposition_utf8_and_ascii_fallback() -> None:
    header = build_content_disposition("밤양갱_桜テスト_vocals.mp3")
    assert header.startswith("attachment;")
    assert "filename=" in header
    assert "filename*=UTF-8''" in header
    # ASCII fallback portion must be latin-1 safe
    ascii_part = header.split(";")[1].strip()
    ascii_part.encode("latin-1")
    expected_quoted = urllib.parse.quote("밤양갱_桜テスト_vocals.mp3", safe="")
    assert expected_quoted in header


def test_stem_stream_and_utf8_downloads(
    client: TestClient,
    tmp_settings: Settings,
    tmp_path: Path,
) -> None:
    sha256 = _seed_stems_in_cache(tmp_settings, tmp_path, "밤양갱_桜テスト.wav")

    # Stream WAV for WebAudio
    stream_resp = client.get(f"/api/audio/{sha256}/stems/vocals?engine=htdemucs_6s")
    assert stream_resp.status_code == 200
    assert stream_resp.headers["content-type"].startswith("audio/wav")

    # Invalid stem rejected
    bad_resp = client.get(f"/api/audio/{sha256}/stems/invalid_stem")
    assert bad_resp.status_code == 422

    # Download WAV with UTF-8 RFC 5987 header
    dl_wav = client.get(
        f"/api/audio/{sha256}/download/vocals?format=wav&engine=htdemucs_6s"
    )
    assert dl_wav.status_code == 200
    cd_wav = dl_wav.headers["content-disposition"]
    assert "filename*=UTF-8''" in cd_wav
    assert urllib.parse.quote("밤양갱_桜テスト_vocals.wav", safe="") in cd_wav

    # Download 320kbps MP3 and verify stream with ffprobe
    dl_mp3 = client.get(
        f"/api/audio/{sha256}/download/vocals?format=mp3&engine=htdemucs_6s"
    )
    assert dl_mp3.status_code == 200
    assert dl_mp3.headers["content-type"].startswith("audio/mpeg")
    cd_mp3 = dl_mp3.headers["content-disposition"]
    assert urllib.parse.quote("밤양갱_桜テスト_vocals.mp3", safe="") in cd_mp3

    out_mp3 = tmp_path / "dl_vocals.mp3"
    out_mp3.write_bytes(dl_mp3.content)
    ffprobe = shutil.which("ffprobe")
    assert ffprobe is not None
    probe = subprocess.run(
        [ffprobe, "-v", "error", "-show_streams", "-of", "json", str(out_mp3)],
        capture_output=True,
        text=True,
        check=True,
    )
    info = json.loads(probe.stdout)
    assert info["streams"][0]["codec_name"] == "mp3"


def test_export_custom_mix_mp3_wav_and_all_muted_error(
    client: TestClient,
    tmp_settings: Settings,
    tmp_path: Path,
) -> None:
    sha256 = _seed_stems_in_cache(tmp_settings, tmp_path, "밤양갱_桜テスト.flac")

    tracks_payload = {
        "vocals": {"volume": 0.0, "muted": True, "solo": False},
        "drums": {"volume": 1.0, "muted": False, "solo": False},
        "bass": {"volume": 1.0, "muted": False, "solo": False},
        "guitar": {"volume": 1.25, "muted": False, "solo": False},
        "piano": {"volume": 0.8, "muted": False, "solo": False},
        "other": {"volume": 0.5, "muted": False, "solo": False},
    }

    resp_mp3 = client.post(
        f"/api/audio/{sha256}/export-mix",
        json={"engine": "htdemucs_6s", "format": "mp3", "tracks": tracks_payload},
    )
    assert resp_mp3.status_code == 200, resp_mp3.text
    assert resp_mp3.headers["content-type"].startswith("audio/mpeg")
    assert (
        urllib.parse.quote("밤양갱_桜テスト_custom_MR.mp3", safe="")
        in resp_mp3.headers["content-disposition"]
    )
    assert len(resp_mp3.content) > 1000

    resp_wav = client.post(
        f"/api/audio/{sha256}/export-mix",
        json={"engine": "htdemucs_6s", "format": "wav", "tracks": tracks_payload},
    )
    assert resp_wav.status_code == 200, resp_wav.text
    assert resp_wav.headers["content-type"].startswith("audio/wav")

    # All muted -> 400
    all_muted = {
        stem: {"volume": 1.0, "muted": True, "solo": False} for stem in STEM_NAMES
    }
    resp_err = client.post(
        f"/api/audio/{sha256}/export-mix",
        json={"engine": "htdemucs_6s", "format": "mp3", "tracks": all_muted},
    )
    assert resp_err.status_code == 400


def test_stream_original_audio_endpoint(
    client: TestClient,
    sample_wav_path: Path,
) -> None:
    with sample_wav_path.open("rb") as f:
        up = client.post("/api/uploads", files={"file": ("track.wav", f, "audio/wav")})
    assert up.status_code == 200
    sha256 = up.json()["sha256"]

    orig = client.get(f"/api/audio/{sha256}/original")
    assert orig.status_code == 200
    assert orig.headers["content-type"].startswith("audio/wav")
    assert len(orig.content) > 44

    missing = client.get("/api/audio/" + "0" * 64 + "/original")
    assert missing.status_code == 404
