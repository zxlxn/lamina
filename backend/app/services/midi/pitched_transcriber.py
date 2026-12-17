from __future__ import annotations

import gc
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import librosa
import numpy as np
import soundfile as sf

from app.config import resolve_ffmpeg_bin, subprocess_hidden_kwargs
from app.schemas import MidiBackendType, StemName
from app.services.midi.types import NoteEvent

_STEM_PITCH_BOUNDS: dict[StemName, tuple[int, int]] = {
    "vocals": (48, 88),
    "bass": (28, 60),
    "guitar": (40, 88),
    "piano": (21, 108),
    "other": (36, 96),
    "drums": (35, 81),
}

_BP_SAMPLE_RATE = 22050
_BP_WINDOW_SAMPLES = 43844
_BP_MIDI_OFFSET = 21  # A0


def _load_mono_22k(audio_path: Path, ffmpeg_bin: str = "ffmpeg") -> tuple[np.ndarray, int]:
    ext = audio_path.suffix.lower()
    if ext in {".wav", ".flac"}:
        data, sr = sf.read(str(audio_path), dtype="float32", always_2d=True)
        mono = np.mean(data, axis=1, dtype=np.float32)
        if int(sr) != _BP_SAMPLE_RATE and mono.size > 0:
            mono = librosa.resample(mono, orig_sr=int(sr), target_sr=_BP_SAMPLE_RATE)
        return mono.astype(np.float32, copy=False), _BP_SAMPLE_RATE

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
        str(_BP_SAMPLE_RATE),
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
        raise RuntimeError("ffmpeg decode timed out for pitched transcription") from exc
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg decode failed for pitched transcription: {err}")
    mono = np.frombuffer(proc.stdout, dtype=np.float32).copy()
    return mono, _BP_SAMPLE_RATE


def select_onnx_providers() -> list[str]:
    """Select ONNX Runtime providers safely (CPU-first on macOS to avoid CoreML hang)."""
    if sys.platform == "darwin":
        return ["CPUExecutionProvider"]
    try:
        import onnxruntime as ort

        available = ort.get_available_providers()
    except Exception:
        return ["CPUExecutionProvider"]
    preferred = [
        p
        for p in (
            "CUDAExecutionProvider",
            "DmlExecutionProvider",
            "CPUExecutionProvider",
        )
        if p in available
    ]
    return preferred or ["CPUExecutionProvider"]


def _decode_basic_pitch_onnx(
    y: np.ndarray,
    onnx_model_path: Path,
    pitch_min: int,
    pitch_max: int,
) -> tuple[list[NoteEvent], MidiBackendType, str]:
    import onnxruntime as ort

    preferred = select_onnx_providers()
    session = ort.InferenceSession(str(onnx_model_path), providers=preferred)
    active_providers = session.get_providers()
    if "CUDAExecutionProvider" in active_providers:
        backend: MidiBackendType = "onnx_cuda"
    elif "DmlExecutionProvider" in active_providers:
        backend = "onnx_dml"
    elif "CoreMLExecutionProvider" in active_providers:
        backend = "onnx_coreml"
    else:
        backend = "onnx_cpu"
    input_name = session.get_inputs()[0].name

    hop_samples = _BP_WINDOW_SAMPLES // 2
    n_samples = y.size
    window_starts = list(range(0, max(1, n_samples), hop_samples))
    if not window_starts:
        window_starts = [0]

    note_chunks: list[np.ndarray] = []
    onset_chunks: list[np.ndarray] = []

    for start_idx in window_starts:
        segment = y[start_idx : start_idx + _BP_WINDOW_SAMPLES]
        if segment.size < _BP_WINDOW_SAMPLES:
            segment = np.pad(segment, (0, _BP_WINDOW_SAMPLES - segment.size))
        inp = segment.reshape(1, _BP_WINDOW_SAMPLES, 1).astype(np.float32)
        outputs: list[Any] = session.run(None, {input_name: inp})
        # Basic Pitch outputs typically map by key or shape (frames, 88)
        out_by_name = {
            meta.name.lower(): arr[0]
            for meta, arr in zip(session.get_outputs(), outputs)
        }
        note_mat = None
        onset_mat = None
        for name, arr in out_by_name.items():
            if "onset" in name:
                onset_mat = arr
            elif "note" in name:
                note_mat = arr
        if note_mat is None:
            note_mat = outputs[0][0]
        if onset_mat is None:
            onset_mat = outputs[1][0] if len(outputs) > 1 else note_mat
        note_chunks.append(note_mat)
        onset_chunks.append(onset_mat)
        if start_idx + _BP_WINDOW_SAMPLES >= n_samples:
            break

    notes: list[NoteEvent] = []
    hop_sec_approx = (_BP_WINDOW_SAMPLES / _BP_SAMPLE_RATE) / max(
        1, note_chunks[0].shape[0]
    )

    for w_idx, (start_idx, n_mat, o_mat) in enumerate(
        zip(window_starts, note_chunks, onset_chunks)
    ):
        base_sec = start_idx / _BP_SAMPLE_RATE
        n_frames, n_bins = n_mat.shape
        for b in range(n_bins):
            midi_pitch = _BP_MIDI_OFFSET + b
            if midi_pitch < pitch_min or midi_pitch > pitch_max:
                continue
            active_start: int | None = None
            peak_prob = 0.0
            for f_idx in range(n_frames):
                prob = float(n_mat[f_idx, b])
                onset_prob = float(o_mat[f_idx, b])
                if active_start is None:
                    if prob >= 0.45 or (onset_prob >= 0.50 and prob >= 0.30):
                        active_start = f_idx
                        peak_prob = prob
                else:
                    if prob > peak_prob:
                        peak_prob = prob
                    if prob < 0.25 or f_idx == n_frames - 1:
                        s_sec = base_sec + active_start * hop_sec_approx
                        e_sec = base_sec + (f_idx + 1) * hop_sec_approx
                        if e_sec > s_sec + 0.02:
                            vel = int(max(35, min(127, 35 + peak_prob * 92)))
                            notes.append(
                                NoteEvent(
                                    pitch=midi_pitch,
                                    start=round(s_sec, 4),
                                    end=round(e_sec, 4),
                                    velocity=vel,
                                )
                            )
                        active_start = None
                        peak_prob = 0.0

    del session, note_chunks, onset_chunks
    gc.collect()
    return notes, backend, f"ONNX Runtime active providers: {', '.join(active_providers)}"


def _transcribe_dsp_monophonic(
    y: np.ndarray,
    sr: int,
    pitch_min: int,
    pitch_max: int,
) -> list[NoteEvent]:
    hop_length = 512
    fmin = float(librosa.midi_to_hz(pitch_min))
    fmax = float(librosa.midi_to_hz(pitch_max))
    f0, voiced_flag, _ = librosa.pyin(
        y,
        fmin=fmin,
        fmax=fmax,
        sr=sr,
        hop_length=hop_length,
        frame_length=2048,
    )
    rms = librosa.feature.rms(y=y, frame_length=2048, hop_length=hop_length)[0]
    global_rms = float(np.max(rms)) + 1e-8
    rms_thresh = 0.05 * global_rms
    frame_sec = hop_length / sr

    notes: list[NoteEvent] = []
    cur_pitch: int | None = None
    cur_start_frame = 0
    cur_peak_rms = 0.0

    for idx in range(len(f0)):
        is_active = (
            bool(voiced_flag[idx])
            and not np.isnan(f0[idx])
            and float(rms[idx]) >= rms_thresh
        )
        midi_val = (
            int(round(float(librosa.hz_to_midi(float(f0[idx]))))) if is_active else None
        )
        if midi_val is not None and (midi_val < pitch_min or midi_val > pitch_max):
            midi_val = None

        if midi_val is None:
            if cur_pitch is not None:
                vel = int(max(40, min(127, 40 + (cur_peak_rms / global_rms) * 87)))
                notes.append(
                    NoteEvent(
                        pitch=cur_pitch,
                        start=round(cur_start_frame * frame_sec, 4),
                        end=round(idx * frame_sec, 4),
                        velocity=vel,
                    )
                )
                cur_pitch = None
        elif cur_pitch is None:
            cur_pitch = midi_val
            cur_start_frame = idx
            cur_peak_rms = float(rms[idx])
        elif abs(midi_val - cur_pitch) >= 1:
            vel = int(max(40, min(127, 40 + (cur_peak_rms / global_rms) * 87)))
            notes.append(
                NoteEvent(
                    pitch=cur_pitch,
                    start=round(cur_start_frame * frame_sec, 4),
                    end=round(idx * frame_sec, 4),
                    velocity=vel,
                )
            )
            cur_pitch = midi_val
            cur_start_frame = idx
            cur_peak_rms = float(rms[idx])
        else:
            cur_peak_rms = max(cur_peak_rms, float(rms[idx]))

    if cur_pitch is not None:
        vel = int(max(40, min(127, 40 + (cur_peak_rms / global_rms) * 87)))
        notes.append(
            NoteEvent(
                pitch=cur_pitch,
                start=round(cur_start_frame * frame_sec, 4),
                end=round(len(f0) * frame_sec, 4),
                velocity=vel,
            )
        )
    return notes


def _transcribe_dsp_polyphonic(
    y: np.ndarray,
    sr: int,
    pitch_min: int,
    pitch_max: int,
) -> list[NoteEvent]:
    hop_length = 512
    fmin = float(librosa.midi_to_hz(24))  # C1
    cqt = np.abs(
        librosa.cqt(
            y,
            sr=sr,
            hop_length=hop_length,
            fmin=fmin,
            n_bins=84,
            bins_per_octave=12,
        )
    )
    if cqt.size == 0:
        return []

    global_max = float(np.max(cqt))
    if global_max <= 1e-6:
        return []

    frame_sec = hop_length / sr
    n_bins, n_frames = cqt.shape
    active_by_pitch: dict[int, tuple[int, float]] = {}
    notes: list[NoteEvent] = []

    for f_idx in range(n_frames):
        col = cqt[:, f_idx]
        col_max = float(np.max(col))
        frame_pitches: dict[int, float] = {}

        if col_max >= 0.08 * global_max:
            thresh = max(0.08 * global_max, 0.25 * col_max)
            # Local spectral peak detection preserves chords + simultaneous lead melody
            for b in range(n_bins):
                val = float(col[b])
                if val < thresh:
                    continue
                left_val = float(col[b - 1]) if b > 0 else 0.0
                right_val = float(col[b + 1]) if b + 1 < n_bins else 0.0
                if val >= left_val and val >= right_val:
                    midi_pitch = 24 + b
                    if pitch_min <= midi_pitch <= pitch_max:
                        frame_pitches[midi_pitch] = val

            # Keep up to 6 strongest peaks per frame
            if len(frame_pitches) > 6:
                top_items = sorted(
                    frame_pitches.items(), key=lambda kv: kv[1], reverse=True
                )[:6]
                frame_pitches = dict(top_items)

        # Close finished notes
        finished = [p for p in active_by_pitch if p not in frame_pitches]
        for p in finished:
            start_f, peak_val = active_by_pitch.pop(p)
            vel = int(max(40, min(127, 40 + (peak_val / global_max) * 87)))
            notes.append(
                NoteEvent(
                    pitch=p,
                    start=round(start_f * frame_sec, 4),
                    end=round(f_idx * frame_sec, 4),
                    velocity=vel,
                )
            )

        # Open or update active notes
        for p, val in frame_pitches.items():
            if p not in active_by_pitch:
                active_by_pitch[p] = (f_idx, val)
            else:
                start_f, prev_val = active_by_pitch[p]
                active_by_pitch[p] = (start_f, max(prev_val, val))

    for p, (start_f, peak_val) in active_by_pitch.items():
        vel = int(max(40, min(127, 40 + (peak_val / global_max) * 87)))
        notes.append(
            NoteEvent(
                pitch=p,
                start=round(start_f * frame_sec, 4),
                end=round(n_frames * frame_sec, 4),
                velocity=vel,
            )
        )

    return sorted(notes, key=lambda n: (n.start, n.pitch))


def transcribe_pitched(
    audio_path: Path,
    stem_name: StemName,
    onnx_model_path: Path | None = None,
    ffmpeg_bin: str = "ffmpeg",
    preloaded_audio: tuple[np.ndarray, int] | None = None,
) -> tuple[list[NoteEvent], MidiBackendType, str]:
    """Transcribe a pitched stem using Basic Pitch ONNX (CoreML/CPU) or DSP fallback."""
    pitch_min, pitch_max = _STEM_PITCH_BOUNDS[stem_name]
    y: np.ndarray | None = None
    try:
        if preloaded_audio is not None:
            raw_y, raw_sr = preloaded_audio
            y = np.asarray(raw_y, dtype=np.float32)
            if int(raw_sr) != _BP_SAMPLE_RATE and y.size > 0:
                y = librosa.resample(
                    y, orig_sr=int(raw_sr), target_sr=_BP_SAMPLE_RATE
                ).astype(np.float32, copy=False)
            sr = _BP_SAMPLE_RATE
        else:
            y, sr = _load_mono_22k(audio_path, ffmpeg_bin=ffmpeg_bin)
        if y.size == 0 or float(np.max(np.abs(y))) < 1e-4:
            return [], "dsp_fallback", "Silent stem; no notes extracted"

        force_dsp = os.environ.get("LAMINA_FORCE_DSP_MIDI") == "1"
        onnx_err: str | None = None
        if not force_dsp and onnx_model_path is not None and onnx_model_path.exists():
            try:
                return _decode_basic_pitch_onnx(y, onnx_model_path, pitch_min, pitch_max)
            except Exception as exc:
                onnx_err = f"{type(exc).__name__}: {exc}"

        if stem_name in ("vocals", "bass"):
            notes = _transcribe_dsp_monophonic(y, sr, pitch_min, pitch_max)
        else:
            notes = _transcribe_dsp_polyphonic(y, sr, pitch_min, pitch_max)

        reason = (
            f"ONNX failed ({onnx_err}); used DSP fallback"
            if onnx_err
            else "Basic Pitch ONNX model not present; used DSP pitch tracking fallback"
        )
        return notes, "dsp_fallback", reason
    finally:
        del y
        gc.collect()
