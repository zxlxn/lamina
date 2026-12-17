from __future__ import annotations

import gc
import subprocess
from pathlib import Path

import librosa
import numpy as np
import soundfile as sf

from app.config import resolve_ffmpeg_bin, subprocess_hidden_kwargs
from app.services.midi.types import NoteEvent

GM_KICK = 36
GM_SNARE = 38
GM_CLOSED_HIHAT = 42
GM_CRASH_CYMBAL = 49


def _load_mono_44k(audio_path: Path, ffmpeg_bin: str = "ffmpeg") -> tuple[np.ndarray, int]:
    ext = audio_path.suffix.lower()
    if ext in {".wav", ".flac"}:
        data, sr = sf.read(str(audio_path), dtype="float32", always_2d=True)
        mono = np.mean(data, axis=1, dtype=np.float32)
        if int(sr) != 44100 and mono.size > 0:
            mono = librosa.resample(mono, orig_sr=int(sr), target_sr=44100)
        return mono.astype(np.float32, copy=False), 44100

    resolved_ffmpeg = resolve_ffmpeg_bin(ffmpeg_bin)
    cmd = [
        resolved_ffmpeg,
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(audio_path),
        "-ac",
        "1",
        "-ar",
        "44100",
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
        raise RuntimeError("ffmpeg drum decode timed out") from exc
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg drum decode failed: {err}")
    mono = np.frombuffer(proc.stdout, dtype=np.float32).copy()
    return mono, 44100


def transcribe_drums(
    audio_path: Path,
    ffmpeg_bin: str = "ffmpeg",
) -> list[NoteEvent]:
    """Transcribe drum audio into GM Ch.10 events (Kick 36, Snare 38, Hi-Hat 42 / Crash 49)."""
    y: np.ndarray | None = None
    try:
        y, sr = _load_mono_44k(audio_path, ffmpeg_bin=ffmpeg_bin)
        if y.size == 0 or float(np.max(np.abs(y))) < 1e-4:
            return []

        hop_length = 512
        onset_env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop_length)
        onset_frames = librosa.onset.onset_detect(
            onset_envelope=onset_env,
            sr=sr,
            hop_length=hop_length,
            backtrack=True,
            delta=0.06,
            wait=3,
        )
        if onset_frames.size == 0:
            return []

        onset_samples = librosa.frames_to_samples(onset_frames, hop_length=hop_length)
        win_len = int(0.065 * sr)
        freqs = np.fft.rfftfreq(win_len, d=1.0 / sr)
        kick_mask = (freqs >= 40.0) & (freqs <= 140.0)
        snare_mask = (freqs >= 180.0) & (freqs <= 900.0)
        hat_mask = (freqs >= 5000.0) & (freqs <= 16000.0)
        window_fn = np.hanning(win_len)

        global_peak = float(np.max(np.abs(y))) + 1e-8
        notes: list[NoteEvent] = []
        sustain_start_offset = int(0.08 * sr)
        sustain_end_offset = int(0.24 * sr)

        for sample_idx in onset_samples:
            start_idx = max(0, int(sample_idx))
            end_idx = start_idx + win_len
            if start_idx >= y.size:
                continue
            chunk = y[start_idx:end_idx]
            if chunk.size < win_len:
                chunk = np.pad(chunk, (0, win_len - chunk.size))

            chunk_rms = float(np.sqrt(np.mean(chunk**2)))
            if chunk_rms < 0.012 * global_peak:
                continue

            spectrum = np.abs(np.fft.rfft(chunk * window_fn)) ** 2
            total_energy = float(np.sum(spectrum)) + 1e-12

            e_kick = float(np.sum(spectrum[kick_mask]))
            e_snare = float(np.sum(spectrum[snare_mask]))
            e_hat = float(np.sum(spectrum[hat_mask]))

            ratios = {
                "kick": e_kick / total_energy,
                "snare": e_snare / total_energy,
                "hat": e_hat / total_energy,
            }
            vel_base = int(max(45, min(127, 45 + (chunk_rms / global_peak) * 82)))
            onset_sec = round(start_idx / sr, 4)

            emitted = False
            if ratios["kick"] >= 0.28:
                notes.append(
                    NoteEvent(
                        pitch=GM_KICK,
                        start=onset_sec,
                        end=round(onset_sec + 0.14, 4),
                        velocity=vel_base,
                    )
                )
                emitted = True
            if ratios["snare"] >= 0.25:
                notes.append(
                    NoteEvent(
                        pitch=GM_SNARE,
                        start=onset_sec,
                        end=round(onset_sec + 0.12, 4),
                        velocity=vel_base,
                    )
                )
                emitted = True
            if ratios["hat"] >= 0.22:
                # Differentiate crisp Hi-Hat (42) from long-sustain Crash Cymbal (49)
                tail_slice = y[
                    start_idx + sustain_start_offset : min(
                        y.size, start_idx + sustain_end_offset
                    )
                ]
                tail_rms = (
                    float(np.sqrt(np.mean(tail_slice**2)))
                    if tail_slice.size > 0
                    else 0.0
                )
                midi_pitch = (
                    GM_CRASH_CYMBAL
                    if (tail_rms / (chunk_rms + 1e-8)) > 0.35
                    else GM_CLOSED_HIHAT
                )
                notes.append(
                    NoteEvent(
                        pitch=midi_pitch,
                        start=onset_sec,
                        end=round(
                            onset_sec + (0.28 if midi_pitch == GM_CRASH_CYMBAL else 0.09),
                            4,
                        ),
                        velocity=vel_base,
                    )
                )
                emitted = True

            if not emitted:
                dominant = max(ratios, key=ratios.get)  # type: ignore[arg-type]
                fallback_pitch = (
                    GM_KICK
                    if dominant == "kick"
                    else GM_SNARE
                    if dominant == "snare"
                    else GM_CLOSED_HIHAT
                )
                notes.append(
                    NoteEvent(
                        pitch=fallback_pitch,
                        start=onset_sec,
                        end=round(onset_sec + 0.10, 4),
                        velocity=vel_base,
                    )
                )

        return notes
    finally:
        del y
        gc.collect()
