from __future__ import annotations

import gc
import os
import time
from pathlib import Path
from typing import Any, Callable

import librosa
import numpy as np

from app.services.midi.dettato_transcriber import JobPausedException
from app.services.midi.pitched_transcriber import (
    _BP_MIDI_OFFSET,
    _BP_SAMPLE_RATE,
    _BP_WINDOW_SAMPLES,
    _load_mono_22k,
    select_onnx_providers,
)
from app.services.midi.types import NoteEvent

_GUITAR_PITCH_MIN = 36
_GUITAR_PITCH_MAX = 90


def extract_basic_pitch_support(
    audio_path: Path,
    onnx_model_path: Path | None,
    ffmpeg_bin: str = "ffmpeg",
    preloaded_audio: tuple[np.ndarray, int] | None = None,
    should_pause: Callable[[], bool] | None = None,
    on_progress: Callable[[float, str], None] | None = None,
    progress_range: tuple[float, float] | None = None,
    timeout_seconds: float = 25.0,
) -> tuple[list[NoteEvent], np.ndarray, float] | None:
    """Run lightweight Basic Pitch ONNX to get note events and stitched frame-level pitch probabilities."""
    if os.environ.get("LAMINA_FORCE_DSP_MIDI") == "1":
        return None
    if onnx_model_path is None or not onnx_model_path.exists():
        return None

    y: np.ndarray | None = None
    session: Any = None
    started_at = time.monotonic()
    try:
        import onnxruntime as ort

        if should_pause is not None and should_pause():
            raise JobPausedException("Transcription paused before guitar ensemble validation")

        if preloaded_audio is not None:
            raw_y, raw_sr = preloaded_audio
            y = np.asarray(raw_y, dtype=np.float32)
            if int(raw_sr) != _BP_SAMPLE_RATE and y.size > 0:
                y = librosa.resample(
                    y, orig_sr=int(raw_sr), target_sr=_BP_SAMPLE_RATE
                ).astype(np.float32, copy=False)
        else:
            y, _sr = _load_mono_22k(audio_path, ffmpeg_bin=ffmpeg_bin)

        if y.size == 0 or float(np.max(np.abs(y))) < 1e-4:
            return None

        preferred = select_onnx_providers()
        session = ort.InferenceSession(str(onnx_model_path), providers=preferred)
        input_name = session.get_inputs()[0].name

        hop_samples = _BP_WINDOW_SAMPLES // 2
        n_samples = y.size
        window_starts = list(range(0, max(1, n_samples), hop_samples))
        if not window_starts:
            window_starts = [0]

        note_chunks: list[np.ndarray] = []
        onset_chunks: list[np.ndarray] = []
        total_windows = len(window_starts)

        for idx, start_idx in enumerate(window_starts):
            if should_pause is not None and should_pause():
                raise JobPausedException("Transcription paused during guitar ensemble validation")
            if time.monotonic() - started_at > timeout_seconds:
                return None

            segment = y[start_idx : start_idx + _BP_WINDOW_SAMPLES]
            if segment.size < _BP_WINDOW_SAMPLES:
                segment = np.pad(segment, (0, _BP_WINDOW_SAMPLES - segment.size))
            inp = segment.reshape(1, _BP_WINDOW_SAMPLES, 1).astype(np.float32)
            outputs: list[Any] = session.run(None, {input_name: inp})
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
            note_chunks.append(np.asarray(note_mat, dtype=np.float32))
            onset_chunks.append(np.asarray(onset_mat, dtype=np.float32))

            if on_progress is not None and progress_range is not None and (
                idx == total_windows - 1 or idx % 4 == 0
            ):
                p0, p1 = progress_range
                frac = float(idx + 1) / float(max(1, total_windows))
                on_progress(round(p0 + (p1 - p0) * frac, 1), "validating_guitar")

            if start_idx + _BP_WINDOW_SAMPLES >= n_samples:
                break

        if not note_chunks or note_chunks[0].ndim != 2 or note_chunks[0].shape[0] <= 0:
            return None

        frames_per_win = note_chunks[0].shape[0]
        n_bins = note_chunks[0].shape[1]
        hop_sec = (_BP_WINDOW_SAMPLES / _BP_SAMPLE_RATE) / float(frames_per_win)
        last_start_frame = int(round((window_starts[len(note_chunks) - 1] / _BP_SAMPLE_RATE) / hop_sec))
        total_frames = max(frames_per_win, last_start_frame + frames_per_win)
        pitch_map = np.zeros((total_frames, n_bins), dtype=np.float32)

        notes: list[NoteEvent] = []
        for start_idx, n_mat, o_mat in zip(window_starts, note_chunks, onset_chunks):
            base_sec = start_idx / _BP_SAMPLE_RATE
            f0 = int(round(base_sec / hop_sec))
            n_frames = n_mat.shape[0]
            f1 = min(total_frames, f0 + n_frames)
            if f1 > f0:
                pitch_map[f0:f1, :] = np.maximum(pitch_map[f0:f1, :], n_mat[: f1 - f0, :])

            for b in range(n_bins):
                midi_pitch = _BP_MIDI_OFFSET + b
                if midi_pitch < _GUITAR_PITCH_MIN or midi_pitch > _GUITAR_PITCH_MAX:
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
                            s_sec = base_sec + active_start * hop_sec
                            e_sec = base_sec + (f_idx + 1) * hop_sec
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

        return notes, pitch_map, float(hop_sec)
    except JobPausedException:
        raise
    except Exception:
        return None
    finally:
        del session, y
        gc.collect()


def cross_validate_guitar_notes(
    dettato_notes: list[NoteEvent],
    bp_notes: list[NoteEvent] | None = None,
    pitch_map: np.ndarray | None = None,
    frame_hop_sec: float = 0.0116,
    weak_velocity_threshold: int = 52,
    time_tol_s: float = 0.050,
    pitch_tol_st: int = 1,
    min_frame_support: float = 0.15,
) -> tuple[list[NoteEvent], dict[str, int]]:
    """Cross-validate Dettato guitar notes against Basic Pitch note events & pitch activation map."""
    if not dettato_notes:
        return [], {"confirmed": 0, "removed_ghosts": 0, "kept_unconfirmed": 0}

    if bp_notes is None and pitch_map is None:
        return list(dettato_notes), {
            "confirmed": 0,
            "removed_ghosts": 0,
            "kept_unconfirmed": len(dettato_notes),
        }

    confirmed = 0
    removed_ghosts = 0
    kept_unconfirmed = 0
    validated: list[NoteEvent] = []
    bp_list = bp_notes or []
    hop = max(1e-4, float(frame_hop_sec))

    for note in dettato_notes:
        agreed = any(
            abs(bn.pitch - note.pitch) <= pitch_tol_st
            and (
                abs(bn.start - note.start) <= time_tol_s
                or (min(bn.end, note.end) - max(bn.start, note.start)) > 0.015
            )
            for bn in bp_list
        )
        if agreed:
            reinforced_vel = min(127, max(note.velocity, int(round(note.velocity * 1.08))))
            validated.append(
                NoteEvent(
                    pitch=note.pitch,
                    start=note.start,
                    end=note.end,
                    velocity=reinforced_vel,
                    pan_score=note.pan_score,
                )
            )
            confirmed += 1
            continue

        peak_prob = 0.0
        if pitch_map is not None and pitch_map.ndim == 2 and pitch_map.shape[0] > 0:
            n_frames, n_bins = pitch_map.shape
            f0 = max(0, int((note.start - time_tol_s) / hop))
            f1 = min(n_frames, max(f0 + 1, int(np.ceil((note.end + time_tol_s) / hop))))
            b0 = max(0, (note.pitch - pitch_tol_st) - _BP_MIDI_OFFSET)
            b1 = min(n_bins, (note.pitch + pitch_tol_st) - _BP_MIDI_OFFSET + 1)
            if f1 > f0 and b1 > b0:
                peak_prob = float(np.max(pitch_map[f0:f1, b0:b1]))

        if peak_prob >= min_frame_support:
            validated.append(
                NoteEvent(
                    pitch=note.pitch,
                    start=note.start,
                    end=note.end,
                    velocity=note.velocity,
                    pan_score=note.pan_score,
                )
            )
            kept_unconfirmed += 1
        elif note.velocity < weak_velocity_threshold:
            removed_ghosts += 1
        else:
            validated.append(
                NoteEvent(
                    pitch=note.pitch,
                    start=note.start,
                    end=note.end,
                    velocity=note.velocity,
                    pan_score=note.pan_score,
                )
            )
            kept_unconfirmed += 1

    return validated, {
        "confirmed": confirmed,
        "removed_ghosts": removed_ghosts,
        "kept_unconfirmed": kept_unconfirmed,
    }


def ensemble_validate_guitar_notes(
    notes: list[NoteEvent],
    audio_path: Path,
    onnx_model_path: Path | None,
    ffmpeg_bin: str = "ffmpeg",
    preloaded_audio: tuple[np.ndarray, int] | None = None,
    should_pause: Callable[[], bool] | None = None,
    on_progress: Callable[[float, str], None] | None = None,
    progress_range: tuple[float, float] | None = None,
    timeout_seconds: float = 25.0,
) -> tuple[list[NoteEvent], dict[str, int]]:
    """Run Basic Pitch support extraction and filter unsupported weak Dettato guitar notes."""
    if not notes:
        return notes, {"confirmed": 0, "removed_ghosts": 0, "kept_unconfirmed": 0}
    if should_pause is not None and should_pause():
        raise JobPausedException("Transcription paused before guitar ensemble validation")
    support = extract_basic_pitch_support(
        audio_path=audio_path,
        onnx_model_path=onnx_model_path,
        ffmpeg_bin=ffmpeg_bin,
        preloaded_audio=preloaded_audio,
        should_pause=should_pause,
        on_progress=on_progress,
        progress_range=progress_range,
        timeout_seconds=timeout_seconds,
    )
    if support is None:
        return list(notes), {
            "confirmed": 0,
            "removed_ghosts": 0,
            "kept_unconfirmed": len(notes),
        }
    bp_notes, pitch_map, hop_sec = support
    return cross_validate_guitar_notes(
        dettato_notes=notes,
        bp_notes=bp_notes,
        pitch_map=pitch_map,
        frame_hop_sec=hop_sec,
    )
