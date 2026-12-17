from __future__ import annotations

import importlib.util
import os
import subprocess
from pathlib import Path
from typing import Any, Callable

import librosa
import numpy as np
import soundfile as sf
import torch

from app.config import (
    configure_torch_runtime,
    resolve_ffmpeg_bin,
    resolve_torch_device,
    subprocess_hidden_kwargs,
)
from app.schemas import MidiBackendType, StemName
from app.services.midi.types import NoteEvent
from app.services.separation.base import cleanup_memory

DETTATO_SR = 16000
CHUNK_SECONDS = 30.0
OVERLAP_SECONDS = 2.0
MIN_END_S = 0.03
SILENCE_RMS_DBFS = -48.0
SILENCE_RMS_LINEAR = float(10.0 ** (SILENCE_RMS_DBFS / 20.0))

ChunkDoneCallback = Callable[[int, int, str, bool], None]


class JobPausedException(Exception):
    """Raised cleanly when a worker observes a pause request at a chunk boundary."""

_STEM_PITCH_BOUNDS: dict[StemName, tuple[int, int]] = {
    "vocals": (48, 88),
    "bass": (28, 60),
    "guitar": (40, 88),
    "piano": (21, 108),
    "other": (36, 96),
    "drums": (35, 81),
}


def is_dettato_available() -> bool:
    return importlib.util.find_spec("dettato") is not None


def _resolve_device() -> str:
    return configure_torch_runtime(resolve_torch_device())


def load_mono_16k(audio_path: Path, ffmpeg_bin: str = "ffmpeg") -> np.ndarray:
    """Decode audio to 1D float32 at Dettato's native 16000 Hz sample rate."""
    ext = audio_path.suffix.lower()
    if ext in {".wav", ".flac"}:
        data, sr = sf.read(str(audio_path), dtype="float32", always_2d=True)
        mono = np.mean(data, axis=1, dtype=np.float32)
        if int(sr) != DETTATO_SR and mono.size > 0:
            mono = librosa.resample(mono, orig_sr=int(sr), target_sr=DETTATO_SR)
        return mono.astype(np.float32, copy=False)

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
        str(DETTATO_SR),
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
        raise RuntimeError("ffmpeg 16kHz decode timed out for Dettato") from exc
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg 16kHz decode failed for Dettato: {err}")
    return np.frombuffer(proc.stdout, dtype=np.float32).copy()


def merge_chunk_notes(
    chunk_notes_list: list[list[NoteEvent]],
    onset_merge_tol_s: float = 0.06,
) -> list[NoteEvent]:
    """Deduplicate and stitch identical-pitch notes across overlapping 30s chunks."""
    flat: list[NoteEvent] = []
    for notes in chunk_notes_list:
        flat.extend(notes)
    if not flat:
        return []

    by_pitch: dict[int, list[NoteEvent]] = {}
    for note in flat:
        by_pitch.setdefault(note.pitch, []).append(note)

    merged_all: list[NoteEvent] = []
    for pitch, pitch_notes in by_pitch.items():
        ordered = sorted(pitch_notes, key=lambda n: (n.start, n.end))
        current = NoteEvent(
            pitch=pitch,
            start=ordered[0].start,
            end=ordered[0].end,
            velocity=ordered[0].velocity,
            pan_score=ordered[0].pan_score,
        )
        for nxt in ordered[1:]:
            overlaps = nxt.start <= current.end + 0.03
            same_onset = abs(nxt.start - current.start) <= onset_merge_tol_s
            if overlaps or same_onset:
                current.start = min(current.start, nxt.start)
                current.end = max(current.end, nxt.end)
                current.velocity = max(current.velocity, nxt.velocity)
            else:
                merged_all.append(current)
                current = NoteEvent(
                    pitch=pitch,
                    start=nxt.start,
                    end=nxt.end,
                    velocity=nxt.velocity,
                    pan_score=nxt.pan_score,
                )
        merged_all.append(current)

    return sorted(merged_all, key=lambda n: (n.start, n.pitch))


def is_chunk_silent(chunk: np.ndarray, rms_threshold: float = SILENCE_RMS_LINEAR) -> bool:
    """Return True when chunk RMS is below the quiet threshold (-48 dBFS by default)."""
    if chunk.size == 0:
        return True
    rms = float(np.sqrt(np.mean(np.square(chunk, dtype=np.float32))))
    return rms < rms_threshold


def compute_chunk_starts(
    num_samples: int,
    sr: int = DETTATO_SR,
    chunk_seconds: float = CHUNK_SECONDS,
    overlap_seconds: float = OVERLAP_SECONDS,
) -> list[int]:
    if num_samples <= 0:
        return []
    chunk_len = max(1, int(round(chunk_seconds * sr)))
    overlap_len = max(0, int(round(overlap_seconds * sr)))
    stride_len = max(1, chunk_len - overlap_len)
    starts: list[int] = [0]
    pos = stride_len
    while pos < num_samples:
        starts.append(pos)
        if pos + chunk_len >= num_samples:
            break
        pos += stride_len
    return starts


def count_active_chunks(
    y_16k: np.ndarray,
    sr: int = DETTATO_SR,
    chunk_seconds: float = CHUNK_SECONDS,
    overlap_seconds: float = OVERLAP_SECONDS,
) -> int:
    """Count non-silent 30s chunks in 16 kHz mono audio before neural inference."""
    arr = np.asarray(y_16k, dtype=np.float32)
    if is_chunk_silent(arr):
        return 0
    chunk_len = max(1, int(round(chunk_seconds * sr)))
    starts = compute_chunk_starts(arr.size, sr=sr, chunk_seconds=chunk_seconds, overlap_seconds=overlap_seconds)
    active = 0
    for s0 in starts:
        s1 = min(arr.size, s0 + chunk_len)
        if not is_chunk_silent(arr[s0:s1]):
            active += 1
    return active


class DettatoPitchedTranscriber:
    """Dettato Stage 1 (Transcriber 15.3M) + Stage 2 (Evidence 4.9M) chunked runner.

    Skips grouper & drums completely and segments audio into 30s chunks with
    2s overlap, releasing MPS/Python memory after every chunk.
    """

    def __init__(
        self,
        device: str | None = None,
        transcriber: Any = None,
        repairer: Any = None,
        chunk_seconds: float = CHUNK_SECONDS,
        overlap_seconds: float = OVERLAP_SECONDS,
    ) -> None:
        self.device = device or _resolve_device()
        self.transcriber = transcriber
        self.repairer = repairer
        self.chunk_seconds = chunk_seconds
        self.overlap_seconds = overlap_seconds

    def load_models(self) -> None:
        if self.transcriber is not None and self.repairer is not None:
            return
        os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
        from dettato.evidence import EvidenceRepairer
        from dettato.transcriber import Transcriber

        if self.transcriber is None:
            self.transcriber = Transcriber.from_pretrained(self.device)
        if self.repairer is None:
            self.repairer = EvidenceRepairer.from_pretrained(self.device)

    def transcribe_array(
        self,
        y_16k: np.ndarray,
        sr: int,
        stem_name: StemName,
        on_progress: Callable[[float, str], None] | None = None,
        progress_range: tuple[float, float] = (0.0, 100.0),
        on_chunk_done: ChunkDoneCallback | None = None,
        initial_chunk_notes: dict[int, list[NoteEvent]] | None = None,
        on_checkpoint: Callable[[int, list[NoteEvent]], None] | None = None,
        should_pause: Callable[[], bool] | None = None,
    ) -> tuple[list[NoteEvent], MidiBackendType, str]:
        self.load_models()
        arr = np.asarray(y_16k, dtype=np.float32)
        if sr != DETTATO_SR and arr.size > 0:
            arr = librosa.resample(arr, orig_sr=sr, target_sr=DETTATO_SR).astype(
                np.float32, copy=False
            )

        backend: MidiBackendType = (
            "dettato_cuda"
            if self.device == "cuda"
            else "dettato_mps"
            if self.device == "mps"
            else "dettato_cpu"
        )
        if is_chunk_silent(arr) or float(np.max(np.abs(arr))) < 1e-4:
            return [], backend, "Silent stem (< -48 dBFS); skipped inference"

        pitch_min, pitch_max = _STEM_PITCH_BOUNDS[stem_name]
        chunk_len = max(1, int(round(self.chunk_seconds * DETTATO_SR)))
        starts = compute_chunk_starts(
            arr.size,
            sr=DETTATO_SR,
            chunk_seconds=self.chunk_seconds,
            overlap_seconds=self.overlap_seconds,
        )

        global_peak = float(np.max(np.abs(arr))) + 1e-8
        chunk_notes_list: list[list[NoteEvent]] = []
        p_start, p_end = progress_range
        total_chunks = max(1, len(starts))
        skipped_silent_chunks = 0

        for idx, s0 in enumerate(starts):
            if should_pause is not None and should_pause():
                raise JobPausedException("Transcription paused at chunk boundary")

            if initial_chunk_notes is not None and idx in initial_chunk_notes:
                saved_notes = list(initial_chunk_notes[idx])
                chunk_notes_list.append(saved_notes)
                if on_progress is not None:
                    frac = (idx + 1) / total_chunks
                    pct = p_start + (p_end - p_start) * frac
                    on_progress(round(pct, 1), f"transcribing_{stem_name}")
                if on_chunk_done is not None:
                    on_chunk_done(idx + 1, total_chunks, f"transcribing_{stem_name}", False)
                continue

            s1 = min(arr.size, s0 + chunk_len)
            chunk = arr[s0:s1]
            chunk_offset_s = s0 / DETTATO_SR

            if is_chunk_silent(chunk):
                skipped_silent_chunks += 1
                if on_checkpoint is not None:
                    on_checkpoint(idx, [])
                if on_progress is not None:
                    frac = (idx + 1) / total_chunks
                    pct = p_start + (p_end - p_start) * frac
                    on_progress(round(pct, 1), f"transcribing_{stem_name}")
                if on_chunk_done is not None:
                    on_chunk_done(idx + 1, total_chunks, f"transcribing_{stem_name}", False)
                if should_pause is not None and should_pause():
                    raise JobPausedException("Transcription paused at chunk boundary")
                continue

            maps = None
            bufs = None
            rep = None
            try:
                with torch.inference_mode():
                    maps, bufs = self.transcriber.run(
                        chunk,
                        hop_frac=0.25,
                        batch=2,
                        taps=("hidden",),
                        sub_hop_frac=None,
                        buf_device="cpu" if self.device == "mps" else None,
                    )
                    hidden = bufs.pop("hidden")
                    rep, _res, _rinfo = self.repairer.from_run(
                        self.transcriber, maps, hidden
                    )

                onsets = rep["onset"]
                offsets = rep["offset"]
                pitches = rep["pitch"]
                scores = rep.get("score")

                local_notes: list[NoteEvent] = []
                for j in range(len(pitches)):
                    pitch_val = int(pitches[j])
                    if pitch_val < pitch_min or pitch_val > pitch_max:
                        continue
                    on_local = max(0.0, float(onsets[j]))
                    off_local = max(on_local + MIN_END_S, float(offsets[j]))

                    # Derive expressive velocity from local chunk RMS + evidence score
                    i0 = max(0, int(on_local * DETTATO_SR))
                    i1 = min(chunk.size, max(i0 + 1, int(off_local * DETTATO_SR)))
                    seg = chunk[i0:i1]
                    seg_rms = (
                        float(np.sqrt(np.mean(seg**2))) if seg.size > 0 else 0.0
                    )
                    score_val = float(scores[j]) if scores is not None else 0.8
                    energy_norm = min(1.0, seg_rms / (0.35 * global_peak))
                    vel = int(
                        max(40, min(127, 40 + (0.65 * energy_norm + 0.35 * min(1.0, score_val)) * 87))
                    )

                    local_notes.append(
                        NoteEvent(
                            pitch=pitch_val,
                            start=round(chunk_offset_s + on_local, 4),
                            end=round(chunk_offset_s + off_local, 4),
                            velocity=vel,
                        )
                    )
                chunk_notes_list.append(local_notes)
                if on_checkpoint is not None:
                    on_checkpoint(idx, local_notes)
            finally:
                del maps, bufs, rep
                cleanup_memory()

            if on_progress is not None:
                frac = (idx + 1) / total_chunks
                pct = p_start + (p_end - p_start) * frac
                on_progress(round(pct, 1), f"transcribing_{stem_name}")
            if on_chunk_done is not None:
                on_chunk_done(idx + 1, total_chunks, f"transcribing_{stem_name}", True)
            if should_pause is not None and should_pause():
                raise JobPausedException("Transcription paused after chunk")

        merged = merge_chunk_notes(chunk_notes_list)
        detail = (
            f"Dettato Stage 1 (Transcriber) + Stage 2 (Evidence) on {self.device.upper()} "
            f"[{len(starts)} x 30s chunk(s), skipped {skipped_silent_chunks} silent, grouper/drums skipped]"
        )
        return merged, backend, detail

    def close(self) -> None:
        self.transcriber = None
        self.repairer = None
        cleanup_memory()
