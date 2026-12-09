from __future__ import annotations

from pathlib import Path

import pytest

from app.services.audio_metadata import AudioValidationError, probe_audio_metadata


def test_probe_wav_fast_soundfile(sample_wav_path: Path) -> None:
    meta = probe_audio_metadata(sample_wav_path)
    assert meta.extractor == "soundfile"
    assert meta.sample_rate == 44100
    assert meta.channels == 2
    assert 0.9 <= meta.duration_seconds <= 1.1
    assert meta.probe_ms < 50.0


def test_probe_mp3_ffprobe(sample_mp3_path: Path) -> None:
    meta = probe_audio_metadata(sample_mp3_path)
    assert meta.extractor == "ffprobe"
    assert meta.sample_rate == 44100
    assert meta.channels == 2
    assert 0.8 <= meta.duration_seconds <= 1.2
    assert meta.probe_ms >= 0.0


def test_probe_rejects_over_10_minutes(long_audio_path: Path) -> None:
    with pytest.raises(AudioValidationError, match="600"):
        probe_audio_metadata(long_audio_path, max_duration_seconds=600.0)


def test_probe_rejects_unsupported_extension(tmp_path: Path) -> None:
    txt_file = tmp_path / "notes.txt"
    txt_file.write_text("hello", encoding="utf-8")
    with pytest.raises(AudioValidationError, match="Unsupported"):
        probe_audio_metadata(txt_file)


def test_probe_rejects_corrupt_audio_without_silencing(corrupt_wav_path: Path) -> None:
    with pytest.raises(AudioValidationError) as exc_info:
        probe_audio_metadata(corrupt_wav_path)
    assert str(exc_info.value).strip() != ""
