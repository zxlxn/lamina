from __future__ import annotations

import gc
import os
import subprocess
import uuid
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Callable

import numpy as np
import soundfile as sf

from app.config import resolve_ffmpeg_bin, subprocess_hidden_kwargs
from app.schemas import STEM_NAMES, SeparationEngineId, StemName

ProgressCallback = Callable[[float, str], None]


def cleanup_memory() -> None:
    """Release Python, CUDA, and Apple Silicon MPS memory between heavy steps."""
    gc.collect()
    try:
        import torch  # type: ignore[import-not-found]
    except ImportError:
        return
    if hasattr(torch, "cuda") and torch.cuda.is_available():
        torch.cuda.empty_cache()
    if hasattr(torch, "mps") and torch.backends.mps.is_available():
        torch.mps.empty_cache()


def decode_audio_stereo_f32(
    audio_path: Path,
    target_sr: int = 44100,
    ffmpeg_bin: str = "ffmpeg",
) -> np.ndarray:
    """Decode WAV/MP3/FLAC/M4A to shape (2, samples) float32 via ffmpeg."""
    resolved_ffmpeg = resolve_ffmpeg_bin(ffmpeg_bin)
    cmd = [
        resolved_ffmpeg,
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(audio_path),
        "-ac",
        "2",
        "-ar",
        str(target_sr),
        "-f",
        "f32le",
        "pipe:1",
    ]
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=180,
            check=False,
            **subprocess_hidden_kwargs(),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"ffmpeg stereo decode timed out for {audio_path.name}") from exc
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg stereo decode failed: {err}")

    interleaved = np.frombuffer(proc.stdout, dtype=np.float32)
    if interleaved.size == 0:
        raise RuntimeError(f"Decoded audio stream is empty for {audio_path.name}")
    frames = interleaved.size // 2
    stereo = interleaved[: frames * 2].reshape(frames, 2).T.copy()
    return stereo


def write_stem_wav_atomic(
    target_path: Path,
    audio_ch_first: np.ndarray,
    samplerate: int,
) -> None:
    """Write shape (channels, samples) float32 array atomically to PCM_16 WAV."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.with_name(f".{target_path.stem}.{uuid.uuid4().hex}.tmp.wav")
    clipped = np.clip(audio_ch_first.T, -1.0, 1.0)
    sf.write(str(tmp_path), clipped, samplerate=samplerate, subtype="PCM_16")
    os.replace(tmp_path, target_path)


def compute_waveform_peaks(wav_path: Path, num_bins: int = 240) -> list[float]:
    """Compute normalized [0.0, 1.0] waveform peak envelope using low-memory block reads."""
    if num_bins <= 0:
        return []

    info = sf.info(str(wav_path))
    total_frames = int(info.frames)
    if total_frames <= 0:
        return [0.0] * num_bins

    peaks = [0.0] * num_bins
    frames_read = 0
    for block in sf.blocks(str(wav_path), blocksize=16384, dtype="float32", always_2d=True):
        n = block.shape[0]
        if n == 0:
            continue
        start_bin = min(num_bins - 1, int((frames_read / total_frames) * num_bins))
        end_bin = min(num_bins, max(start_bin + 1, int(((frames_read + n) / total_frames) * num_bins)))
        block_peak = float(np.max(np.abs(block)))
        if end_bin - start_bin == 1:
            if block_peak > peaks[start_bin]:
                peaks[start_bin] = block_peak
        else:
            # Split block across spanned bins for accurate short-file envelopes
            span = end_bin - start_bin
            chunk_len = max(1, n // span)
            for idx in range(span):
                sub = block[idx * chunk_len : (idx + 1) * chunk_len if idx + 1 < span else n]
                if sub.size > 0:
                    val = float(np.max(np.abs(sub)))
                    if val > peaks[start_bin + idx]:
                        peaks[start_bin + idx] = val
        frames_read += n

    max_peak = max(peaks) if peaks else 0.0
    if max_peak > 0.0:
        return [round(min(1.0, p / max_peak), 4) for p in peaks]
    return [0.0] * num_bins


class SeparationEngine(ABC):
    engine_id: SeparationEngineId

    @abstractmethod
    def is_available(self) -> bool:
        """Return whether the engine runtime is ready."""

    @abstractmethod
    def unavailable_reason(self) -> str:
        """Return human-readable reason when unavailable."""

    @abstractmethod
    def separate(
        self,
        audio_path: Path,
        output_dir: Path,
        on_progress: ProgressCallback | None = None,
        ffmpeg_bin: str = "ffmpeg",
    ) -> dict[StemName, Path]:
        """Separate audio into 6 stem WAV files in output_dir."""


class MockFastSeparationEngine(SeparationEngine):
    """Deterministic 6-stem engine for fast automated tests when LAMINA_MOCK_SEPARATION=1."""

    def __init__(self, engine_id: SeparationEngineId = "htdemucs_6s") -> None:
        self.engine_id = engine_id

    def is_available(self) -> bool:
        return True

    def unavailable_reason(self) -> str:
        return ""

    def separate(
        self,
        audio_path: Path,
        output_dir: Path,
        on_progress: ProgressCallback | None = None,
        ffmpeg_bin: str = "ffmpeg",
    ) -> dict[StemName, Path]:
        output_dir.mkdir(parents=True, exist_ok=True)
        if on_progress:
            on_progress(35.0, "loading_model")

        stereo = decode_audio_stereo_f32(audio_path, target_sr=44100, ffmpeg_bin=ffmpeg_bin)
        if on_progress:
            on_progress(65.0, "separating_stems")

        result: dict[StemName, Path] = {}
        scales = {
            "vocals": 0.45,
            "drums": 0.35,
            "bass": 0.30,
            "guitar": 0.25,
            "piano": 0.25,
            "other": 0.20,
        }
        for stem in STEM_NAMES:
            target = output_dir / f"{stem}.wav"
            write_stem_wav_atomic(target, stereo * scales[stem], samplerate=44100)
            result[stem] = target

        if on_progress:
            on_progress(88.0, "writing_stems")
        cleanup_memory()
        return result
