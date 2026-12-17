from __future__ import annotations

import gc
import subprocess
from pathlib import Path
from typing import Literal

import librosa
import numpy as np
import soundfile as sf

from app.config import resolve_ffmpeg_bin, subprocess_hidden_kwargs
from app.schemas import MusicAnalysisResult

_PITCH_CLASSES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]

# Krumhansl-Schmuckler key profiles
_MAJOR_PROFILE = np.array(
    [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88],
    dtype=np.float64,
)
_MINOR_PROFILE = np.array(
    [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17],
    dtype=np.float64,
)


def _load_mono_for_analysis(
    audio_path: Path,
    target_sr: int = 22050,
    max_seconds: float = 120.0,
    ffmpeg_bin: str = "ffmpeg",
) -> tuple[np.ndarray, int]:
    """Decode up to max_seconds as mono float32 without triggering audioread warnings."""
    ext = audio_path.suffix.lower()
    if ext in {".wav", ".flac"}:
        with sf.SoundFile(str(audio_path)) as f:
            sr = int(f.samplerate)
            max_frames = min(len(f), int(max_seconds * sr))
            data = f.read(frames=max_frames, dtype="float32", always_2d=True)
        mono = np.mean(data, axis=1, dtype=np.float32)
        if sr != target_sr and mono.size > 0:
            mono = librosa.resample(mono, orig_sr=sr, target_sr=target_sr)
            sr = target_sr
        return mono.astype(np.float32, copy=False), sr

    resolved_ffmpeg = resolve_ffmpeg_bin(ffmpeg_bin)
    cmd = [
        resolved_ffmpeg,
        "-nostdin",
        "-v",
        "error",
        "-t",
        str(max_seconds),
        "-i",
        str(audio_path),
        "-ac",
        "1",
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
            timeout=60,
            check=False,
            **subprocess_hidden_kwargs(),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(
            f"ffmpeg timed out during BPM/Key decode for {audio_path.name}"
        ) from exc
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg decode failed for BPM/Key analysis: {err}")
    mono = np.frombuffer(proc.stdout, dtype=np.float32).copy()
    return mono, target_sr


def _corrcoef_safe(a: np.ndarray, b: np.ndarray) -> float:
    a_std = float(np.std(a))
    b_std = float(np.std(b))
    if a_std == 0.0 or b_std == 0.0:
        return 0.0
    corr = float(np.corrcoef(a, b)[0, 1])
    if np.isnan(corr):
        return 0.0
    return corr


def analyze_bpm_and_key(
    audio_path: Path,
    ffmpeg_bin: str = "ffmpeg",
) -> MusicAnalysisResult:
    """Estimate BPM and musical key using librosa + Krumhansl-Schmuckler profiles."""
    y: np.ndarray | None = None
    chroma: np.ndarray | None = None
    try:
        y, sr = _load_mono_for_analysis(audio_path, ffmpeg_bin=ffmpeg_bin)
        if y.size == 0:
            return MusicAnalysisResult(
                bpm=0.0,
                key_tonic="C",
                key_mode="major",
                key_label="C major",
                key_confidence=0.0,
            )

        tempo_raw, _ = librosa.beat.beat_track(y=y, sr=sr)
        if isinstance(tempo_raw, np.ndarray):
            bpm_val = float(tempo_raw.flat[0]) if tempo_raw.size > 0 else 0.0
        else:
            bpm_val = float(tempo_raw)
        if np.isnan(bpm_val) or bpm_val < 0.0:
            bpm_val = 0.0

        try:
            chroma = librosa.feature.chroma_cqt(y=y, sr=sr)
        except Exception:
            chroma = librosa.feature.chroma_stft(y=y, sr=sr)

        chroma_mean = np.mean(chroma, axis=1)
        best_corr = -1.0
        best_tonic = "C"
        best_mode: Literal["major", "minor"] = "major"

        for idx, tonic in enumerate(_PITCH_CLASSES):
            major_corr = _corrcoef_safe(chroma_mean, np.roll(_MAJOR_PROFILE, idx))
            if major_corr > best_corr:
                best_corr = major_corr
                best_tonic = tonic
                best_mode = "major"

            minor_corr = _corrcoef_safe(chroma_mean, np.roll(_MINOR_PROFILE, idx))
            if minor_corr > best_corr:
                best_corr = minor_corr
                best_tonic = tonic
                best_mode = "minor"

        confidence = max(0.0, min(1.0, (best_corr + 1.0) / 2.0))
        return MusicAnalysisResult(
            bpm=round(bpm_val, 1),
            key_tonic=best_tonic,
            key_mode=best_mode,
            key_label=f"{best_tonic} {best_mode}",
            key_confidence=round(confidence, 3),
        )
    finally:
        del y, chroma
        gc.collect()
