from __future__ import annotations

import shutil
import subprocess
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture()
def tmp_settings(tmp_path: Path) -> Settings:
    settings = Settings(tmp_dir=tmp_path / "tmp")
    settings.ensure_dirs()
    return settings


@pytest.fixture()
def client(tmp_settings: Settings):
    app = create_app(tmp_settings)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def sample_wav_path(tmp_path: Path) -> Path:
    wav_path = tmp_path / "sample.wav"
    sample_rate = 44100
    channels = 2
    sample_width = 2
    n_frames = sample_rate  # 1.0 second
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sample_width)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00" * (n_frames * channels * sample_width))
    return wav_path


@pytest.fixture()
def sample_mp3_path(tmp_path: Path) -> Path:
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None, "ffmpeg must be installed for MP3 test fixture"
    mp3_path = tmp_path / "sample.mp3"
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=44100:cl=stereo",
            "-t",
            "1",
            "-q:a",
            "9",
            str(mp3_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"ffmpeg failed: {proc.stderr}"
    return mp3_path


@pytest.fixture()
def long_audio_path(tmp_path: Path) -> Path:
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None, "ffmpeg must be installed for long audio fixture"
    flac_path = tmp_path / "too_long.flac"
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=8000:cl=mono",
            "-t",
            "605",
            "-c:a",
            "flac",
            str(flac_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"ffmpeg failed: {proc.stderr}"
    return flac_path


@pytest.fixture()
def corrupt_wav_path(tmp_path: Path) -> Path:
    broken = tmp_path / "broken.wav"
    broken.write_bytes(b"not-a-valid-audio-file")
    return broken
