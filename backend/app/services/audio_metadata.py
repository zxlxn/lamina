from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import soundfile as sf

from app.config import resolve_ffprobe_bin, subprocess_hidden_kwargs
from app.schemas import AudioMetadata

ALLOWED_EXTENSIONS = {".wav", ".mp3", ".flac", ".m4a"}
_SOUNDFILE_EXTENSIONS = {".wav", ".flac"}


class AudioValidationError(ValueError):
    """Raised when an audio file fails format, header, or limit validation."""


def _probe_with_ffprobe(
    file_path: Path,
    ffprobe_bin: str,
) -> tuple[str, float, int, int]:
    resolved_ffprobe = resolve_ffprobe_bin(ffprobe_bin)
    cmd = [
        resolved_ffprobe,
        "-v",
        "error",
        "-select_streams",
        "a:0",
        "-show_entries",
        "stream=sample_rate,channels,duration,codec_name:format=duration,format_name",
        "-of",
        "json",
        str(file_path),
    ]
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
            **subprocess_hidden_kwargs(),
        )
    except FileNotFoundError as exc:
        raise AudioValidationError(
            f"ffprobe binary '{resolved_ffprobe}' not found: {exc}"
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise AudioValidationError(
            f"ffprobe timed out while reading header for {file_path.name}"
        ) from exc

    if proc.returncode != 0:
        stderr = proc.stderr.strip() or f"exit code {proc.returncode}"
        raise AudioValidationError(f"ffprobe failed: {stderr}")

    try:
        payload = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise AudioValidationError(
            f"ffprobe returned invalid JSON: {exc}; stdout={proc.stdout!r}"
        ) from exc

    streams = payload.get("streams") or []
    fmt = payload.get("format") or {}
    if not streams:
        raise AudioValidationError("No audio stream found in file")

    stream = streams[0]
    raw_sr = stream.get("sample_rate")
    raw_ch = stream.get("channels")
    raw_dur = stream.get("duration") or fmt.get("duration")

    try:
        sample_rate = int(raw_sr)
        channels = int(raw_ch)
        duration_seconds = float(raw_dur)
    except (TypeError, ValueError) as exc:
        raise AudioValidationError(
            f"Missing or invalid audio stream fields in ffprobe output: "
            f"sample_rate={raw_sr!r}, channels={raw_ch!r}, duration={raw_dur!r}"
        ) from exc

    format_name = (
        file_path.suffix.lstrip(".").lower()
        or str(fmt.get("format_name") or "unknown").split(",")[0]
    )
    return format_name, duration_seconds, sample_rate, channels


def probe_audio_metadata(
    file_path: Path,
    max_duration_seconds: float = 600.0,
    ffprobe_bin: str = "ffprobe",
) -> AudioMetadata:
    """Read header metadata without decoding full audio."""
    if not file_path.exists():
        raise AudioValidationError(f"File does not exist: {file_path}")

    ext = file_path.suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise AudioValidationError(
            f"Unsupported audio format '{ext or '(none)'}'. "
            f"Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}"
        )

    file_size_bytes = file_path.stat().st_size
    if file_size_bytes <= 0:
        raise AudioValidationError("Uploaded audio file is empty")

    t0 = time.perf_counter()
    extractor: str
    soundfile_error: str | None = None

    if ext in _SOUNDFILE_EXTENSIONS:
        try:
            info = sf.info(str(file_path))
            format_name = (info.format or ext.lstrip(".")).lower()
            duration_seconds = float(info.duration)
            sample_rate = int(info.samplerate)
            channels = int(info.channels)
            extractor = "soundfile"
        except Exception as exc:
            soundfile_error = f"{type(exc).__name__}: {exc}"
            try:
                format_name, duration_seconds, sample_rate, channels = (
                    _probe_with_ffprobe(file_path, ffprobe_bin)
                )
                extractor = "ffprobe"
            except AudioValidationError as ff_exc:
                raise AudioValidationError(
                    f"Failed to read audio header via soundfile ({soundfile_error}) "
                    f"and ffprobe ({ff_exc})"
                ) from ff_exc
    else:
        format_name, duration_seconds, sample_rate, channels = _probe_with_ffprobe(
            file_path, ffprobe_bin
        )
        extractor = "ffprobe"

    probe_ms = round((time.perf_counter() - t0) * 1000.0, 3)

    if sample_rate <= 0 or channels <= 0 or duration_seconds <= 0:
        raise AudioValidationError(
            f"Invalid audio stream metadata: duration={duration_seconds}, "
            f"sample_rate={sample_rate}, channels={channels}"
        )

    if duration_seconds > max_duration_seconds:
        raise AudioValidationError(
            f"Audio duration {duration_seconds:.2f}s exceeds maximum limit of "
            f"{max_duration_seconds:.0f}s (10 minutes)"
        )

    return AudioMetadata(
        format=format_name,
        duration_seconds=round(duration_seconds, 4),
        sample_rate=sample_rate,
        channels=channels,
        file_size_bytes=file_size_bytes,
        extractor=extractor,  # type: ignore[arg-type]
        probe_ms=probe_ms,
    )
