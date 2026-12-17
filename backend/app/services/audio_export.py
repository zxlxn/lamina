from __future__ import annotations

import os
import re
import subprocess
import urllib.parse
import uuid
from pathlib import Path

from app.config import resolve_ffmpeg_bin, subprocess_hidden_kwargs
from app.schemas import AudioExportFormat, AudioTrackName, TrackMixSetting


def build_content_disposition(utf8_filename: str) -> str:
    """Build RFC 5987 Content-Disposition with ASCII fallback + UTF-8 percent-encoding."""
    cleaned = utf8_filename.replace("\r", "").replace("\n", "").replace('"', "")
    cleaned = cleaned.replace("/", "_").replace("\\", "_").strip()
    if not cleaned:
        cleaned = "lamina_audio.mp3"

    path_obj = Path(cleaned)
    ext = path_obj.suffix if path_obj.suffix else ""
    stem = path_obj.stem if ext else cleaned

    ascii_stem = "".join(ch if 32 <= ord(ch) < 127 else "_" for ch in stem)
    ascii_stem = re.sub(r"_+", "_", ascii_stem).strip("._ ")
    if not ascii_stem:
        ascii_stem = "lamina_track"

    ascii_ext = "".join(ch for ch in ext if 32 <= ord(ch) < 127)
    ascii_fallback = f"{ascii_stem}{ascii_ext}"
    quoted_utf8 = urllib.parse.quote(cleaned, safe="")
    return f'attachment; filename="{ascii_fallback}"; filename*=UTF-8\'\'{quoted_utf8}'


def resolve_effective_gains(
    tracks: dict[AudioTrackName, TrackMixSetting],
) -> dict[AudioTrackName, float]:
    """Resolve effective linear gain per active stem honoring Solo and Mute."""
    any_solo = any(setting.solo for setting in tracks.values())
    active: dict[AudioTrackName, float] = {}
    for stem, setting in tracks.items():
        if setting.muted or setting.volume <= 0.0:
            continue
        if any_solo and not setting.solo:
            continue
        active[stem] = float(setting.volume)
    return active


def ensure_stem_mp3(
    stem_wav: Path,
    target_mp3: Path,
    ffmpeg_bin: str = "ffmpeg",
) -> Path:
    """Transcode a stem WAV to 320kbps MP3 atomically and cache it."""
    if target_mp3.exists():
        return target_mp3

    target_mp3.parent.mkdir(parents=True, exist_ok=True)
    tmp_mp3 = target_mp3.with_name(f".{target_mp3.stem}.{uuid.uuid4().hex}.tmp.mp3")
    resolved_ffmpeg = resolve_ffmpeg_bin(ffmpeg_bin)
    cmd = [
        resolved_ffmpeg,
        "-nostdin",
        "-y",
        "-v",
        "error",
        "-i",
        str(stem_wav),
        "-codec:a",
        "libmp3lame",
        "-b:a",
        "320k",
        "-ar",
        "44100",
        str(tmp_mp3),
    ]
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
            **subprocess_hidden_kwargs(),
        )
    except subprocess.TimeoutExpired as exc:
        if tmp_mp3.exists():
            tmp_mp3.unlink()
        raise RuntimeError("ffmpeg stem export timed out") from exc
    if proc.returncode != 0:
        if tmp_mp3.exists():
            tmp_mp3.unlink()
        raise RuntimeError(f"ffmpeg stem export failed: {proc.stderr.strip()}")

    os.replace(tmp_mp3, target_mp3)
    return target_mp3


def render_custom_mix(
    stem_paths: dict[AudioTrackName, Path],
    tracks: dict[AudioTrackName, TrackMixSetting],
    output_format: AudioExportFormat,
    exports_dir: Path,
    ffmpeg_bin: str = "ffmpeg",
) -> Path:
    """Render active stems with mixer gains into 320kbps MP3 or WAV."""
    effective_gains = resolve_effective_gains(tracks)
    if not effective_gains:
        raise ValueError(
            "At least one active (unmuted, volume > 0) stem is required to export a mix"
        )

    exports_dir.mkdir(parents=True, exist_ok=True)
    out_path = exports_dir / f"mix_{uuid.uuid4().hex}.{output_format}"

    resolved_ffmpeg = resolve_ffmpeg_bin(ffmpeg_bin)
    cmd: list[str] = [resolved_ffmpeg, "-nostdin", "-y", "-v", "error"]
    filter_parts: list[str] = []
    mixed_labels: list[str] = []

    for idx, (stem, gain) in enumerate(effective_gains.items()):
        stem_path = stem_paths.get(stem)
        if stem_path is None or not stem_path.exists():
            raise FileNotFoundError(f"Missing stem audio file for '{stem}'")
        cmd.extend(["-i", str(stem_path)])
        label = f"s{idx}"
        filter_parts.append(f"[{idx}:a]volume={gain:.4f}[{label}]")
        mixed_labels.append(f"[{label}]")

    if len(mixed_labels) == 1:
        filter_parts.append(f"{mixed_labels[0]}alimiter=limit=0.98[out]")
    else:
        inputs_expr = "".join(mixed_labels)
        filter_parts.append(
            f"{inputs_expr}amix=inputs={len(mixed_labels)}:duration=longest:"
            f"dropout_transition=0:normalize=0,alimiter=limit=0.98[out]"
        )

    cmd.extend(["-filter_complex", ";".join(filter_parts), "-map", "[out]"])
    if output_format == "mp3":
        cmd.extend(["-codec:a", "libmp3lame", "-b:a", "320k", "-ar", "44100"])
    else:
        cmd.extend(["-codec:a", "pcm_s16le", "-ar", "44100"])
    cmd.append(str(out_path))

    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
            **subprocess_hidden_kwargs(),
        )
    except subprocess.TimeoutExpired as exc:
        if out_path.exists():
            out_path.unlink()
        raise RuntimeError("ffmpeg custom mix export timed out") from exc
    if proc.returncode != 0:
        if out_path.exists():
            out_path.unlink()
        raise RuntimeError(f"ffmpeg custom mix export failed: {proc.stderr.strip()}")

    return out_path
