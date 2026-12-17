from __future__ import annotations

import importlib.util
import logging
import os
from pathlib import Path
from typing import cast

import librosa
import numpy as np
import torch

from app.config import configure_torch_runtime, resolve_torch_device
from app.schemas import MidiBackendType, StemName
from app.services.midi.dettato_transcriber import load_mono_16k
from app.services.midi.types import NoteEvent
from app.services.separation.base import cleanup_memory

logger = logging.getLogger(__name__)

FCPE_SR = 16000
FCPE_HOP = 160
FCPE_HOP_SEC = FCPE_HOP / float(FCPE_SR)  # 0.01 s
CHUNK_SECONDS = 60.0

_STEM_FCPE_CONFIG: dict[StemName, tuple[float, float, int, int, float]] = {
    # (f0_min, f0_max, pitch_min, pitch_max, energy_gate_db)
    "vocals": (80.0, 1100.0, 45, 88, -44.0),
    "bass": (36.0, 392.0, 28, 60, -42.0),
    "guitar": (75.0, 1320.0, 40, 88, -45.0),
}


def is_fcpe_available() -> bool:
    if os.environ.get("LAMINA_FORCE_DSP_MIDI") == "1":
        return False
    return importlib.util.find_spec("torchfcpe") is not None


def _backend_for_device(device: str) -> MidiBackendType:
    if device.startswith("cuda"):
        return "fcpe_cuda"
    if device == "mps":
        return "fcpe_mps"
    return "fcpe_cpu"


def extract_fcpe_f0(
    audio_16k: np.ndarray,
    sr: int = FCPE_SR,
    f0_min: float = 40.0,
    f0_max: float = 1100.0,
    device: str | None = None,
) -> tuple[np.ndarray, float, MidiBackendType]:
    """Extract 1D F0 contour (Hz, 0.0 for unvoiced) using MIT-licensed TorchFCPE."""
    if audio_16k.size == 0:
        dev = configure_torch_runtime(device or resolve_torch_device())
        return np.zeros(0, dtype=np.float32), FCPE_HOP_SEC, _backend_for_device(dev)

    y = np.ascontiguousarray(audio_16k, dtype=np.float32)
    if sr != FCPE_SR and y.size > 0:
        y = librosa.resample(y, orig_sr=sr, target_sr=FCPE_SR).astype(
            np.float32, copy=False
        )

    hub_dir = Path(os.environ.get("LAMINA_TMP_DIR", "tmp")) / "models" / "torch_hub"
    hub_dir.mkdir(parents=True, exist_ok=True)
    torch.hub.set_dir(str(hub_dir))

    from torchfcpe import spawn_bundled_infer_model

    target_device = configure_torch_runtime(device or resolve_torch_device())
    model = None
    try:
        try:
            model = spawn_bundled_infer_model(device=target_device)
        except Exception as exc:
            if target_device != "cpu":
                logger.warning(
                    "TorchFCPE failed to init on %s (%s); retrying CPU",
                    target_device,
                    exc,
                )
                target_device = configure_torch_runtime("cpu")
                model = spawn_bundled_infer_model(device=target_device)
            else:
                raise

        chunk_samples = int(CHUNK_SECONDS * FCPE_SR)
        f0_chunks: list[np.ndarray] = []

        for start_idx in range(0, y.size, chunk_samples):
            chunk = y[start_idx : start_idx + chunk_samples]
            if chunk.size < 320:
                n_pad = max(1, chunk.size // FCPE_HOP)
                f0_chunks.append(np.zeros(n_pad, dtype=np.float32))
                continue

            target_len = max(1, int(round(chunk.size / float(FCPE_HOP))))
            tensor = torch.from_numpy(chunk).float().unsqueeze(0).unsqueeze(-1)
            tensor = tensor.to(target_device)

            with torch.inference_mode():
                out = model.infer(
                    tensor,
                    sr=FCPE_SR,
                    decoder_mode="local_argmax",
                    threshold=0.006,
                    f0_min=float(f0_min),
                    f0_max=float(f0_max),
                    interp_uv=False,
                    output_interp_target_length=target_len,
                )

            f0_np = out.detach().cpu().numpy().reshape(-1).astype(np.float32)
            f0_np = np.where(np.isfinite(f0_np) & (f0_np > 0.0), f0_np, 0.0).astype(
                np.float32
            )
            f0_chunks.append(f0_np)
            del tensor, out

        f0_full = (
            np.concatenate(f0_chunks)
            if f0_chunks
            else np.zeros(0, dtype=np.float32)
        )
        return f0_full, FCPE_HOP_SEC, _backend_for_device(target_device)
    finally:
        del model
        cleanup_memory()


def _median_smooth_1d(vals: np.ndarray, width: int = 5) -> np.ndarray:
    if vals.size < 3 or width <= 1:
        return vals
    half = width // 2
    out = np.empty_like(vals)
    for i in range(vals.size):
        lo = max(0, i - half)
        hi = min(vals.size, i + half + 1)
        out[i] = float(np.median(vals[lo:hi]))
    return out


def segment_f0_to_monophonic_notes(
    f0_hz: np.ndarray,
    audio_16k: np.ndarray,
    sr: int = FCPE_SR,
    hop_sec: float = FCPE_HOP_SEC,
    pitch_min: int = 28,
    pitch_max: int = 88,
    min_duration_ms: float = 60.0,
    energy_gate_db: float = -45.0,
) -> list[NoteEvent]:
    """Convert an F0 contour + 16k audio into clean, zero-chord monophonic NoteEvents."""
    f0 = np.asarray(f0_hz, dtype=np.float32).reshape(-1)
    y = np.asarray(audio_16k, dtype=np.float32).reshape(-1)
    n_frames = f0.size
    if n_frames == 0 or y.size == 0 or hop_sec <= 0.0:
        return []

    hop_samples = max(1, int(round(hop_sec * sr)))
    win_half = max(hop_samples, 256)
    frame_rms = np.zeros(n_frames, dtype=np.float32)
    for idx in range(n_frames):
        center = idx * hop_samples
        lo = max(0, center - win_half)
        hi = min(y.size, center + win_half)
        if hi > lo:
            seg = y[lo:hi]
            frame_rms[idx] = float(np.sqrt(np.mean(np.square(seg, dtype=np.float32))))

    peak_rms = float(np.max(frame_rms))
    if peak_rms <= 1e-6:
        return []

    rms_floor = max(float(10.0 ** (energy_gate_db / 20.0)), 0.04 * peak_rms)
    voiced = (f0 > 10.0) & np.isfinite(f0) & (frame_rms >= rms_floor)
    if not np.any(voiced):
        return []

    frac_midi = np.zeros(n_frames, dtype=np.float32)
    frac_midi[voiced] = 69.0 + 12.0 * np.log2(f0[voiced] / 440.0)

    # Bridge 1-2 frame (<=20ms) micro-dropouts inside steady held notes
    i = 1
    while i < n_frames - 1:
        if not voiced[i] and voiced[i - 1]:
            gap_end = i
            while gap_end < n_frames and not voiced[gap_end] and (gap_end - i) < 2:
                gap_end += 1
            if (
                gap_end < n_frames
                and voiced[gap_end]
                and (gap_end - i) <= 2
                and abs(float(frac_midi[i - 1]) - float(frac_midi[gap_end])) <= 0.8
            ):
                interp = 0.5 * (float(frac_midi[i - 1]) + float(frac_midi[gap_end]))
                for g in range(i, gap_end):
                    voiced[g] = True
                    frac_midi[g] = interp
                i = gap_end
                continue
        i += 1

    # Median-smooth within each contiguous voiced island (absorbs vibrato jitter)
    smoothed_midi = frac_midi.copy()
    idx = 0
    while idx < n_frames:
        if not voiced[idx]:
            idx += 1
            continue
        end = idx
        while end < n_frames and voiced[end]:
            end += 1
        smoothed_midi[idx:end] = _median_smooth_1d(frac_midi[idx:end], width=5)
        idx = end

    # Segment runs by semitone stability
    raw_segments: list[tuple[int, int, int, float]] = []
    cur_start: int | None = None
    cur_vals: list[float] = []
    cur_rms_peak = 0.0

    def _flush(end_frame: int) -> None:
        nonlocal cur_start, cur_vals, cur_rms_peak
        if cur_start is None or not cur_vals:
            cur_start = None
            cur_vals = []
            cur_rms_peak = 0.0
            return
        pitch_i = int(round(float(np.median(cur_vals))))
        raw_segments.append((cur_start, end_frame, pitch_i, cur_rms_peak))
        cur_start = None
        cur_vals = []
        cur_rms_peak = 0.0

    for f_idx in range(n_frames):
        if not voiced[f_idx]:
            _flush(f_idx)
            continue
        val = float(smoothed_midi[f_idx])
        r_val = float(frame_rms[f_idx])
        if cur_start is None:
            cur_start = f_idx
            cur_vals = [val]
            cur_rms_peak = r_val
        else:
            ref_pitch = float(np.median(cur_vals))
            if abs(val - ref_pitch) > 0.55 and len(cur_vals) >= 2:
                _flush(f_idx)
                cur_start = f_idx
                cur_vals = [val]
                cur_rms_peak = r_val
            else:
                cur_vals.append(val)
                if r_val > cur_rms_peak:
                    cur_rms_peak = r_val
    _flush(n_frames)

    min_dur_sec = max(0.02, min_duration_ms / 1000.0)
    notes: list[NoteEvent] = []
    for s_f, e_f, pitch_i, r_peak in raw_segments:
        if pitch_i < pitch_min or pitch_i > pitch_max:
            continue
        s_sec = round(s_f * hop_sec, 4)
        e_sec = round(e_f * hop_sec, 4)
        if (e_sec - s_sec) < min_dur_sec:
            continue
        vel = int(max(42, min(122, round(42.0 + (r_peak / peak_rms) * 80.0))))
        if notes and s_sec < notes[-1].end:
            s_sec = notes[-1].end
        if (e_sec - s_sec) < min_dur_sec:
            continue
        notes.append(
            NoteEvent(
                pitch=pitch_i,
                start=s_sec,
                end=e_sec,
                velocity=vel,
            )
        )
    return notes


def transcribe_monophonic_fcpe(
    audio_path: Path,
    stem_name: StemName,
    ffmpeg_bin: str = "ffmpeg",
    min_duration_ms: float = 60.0,
) -> tuple[list[NoteEvent], MidiBackendType, str]:
    """Transcribe monophonic stems (vocals / bass) with TorchFCPE F0 + median segmentation."""
    y_16k = load_mono_16k(audio_path, ffmpeg_bin=ffmpeg_bin)
    f0_min, f0_max, p_min, p_max, gate_db = _STEM_FCPE_CONFIG.get(
        stem_name, (60.0, 1100.0, 36, 96, -45.0)
    )
    f0_hz, hop_sec, backend = extract_fcpe_f0(
        y_16k, sr=FCPE_SR, f0_min=f0_min, f0_max=f0_max
    )
    notes = segment_f0_to_monophonic_notes(
        f0_hz=f0_hz,
        audio_16k=y_16k,
        sr=FCPE_SR,
        hop_sec=hop_sec,
        pitch_min=p_min,
        pitch_max=p_max,
        min_duration_ms=min_duration_ms,
        energy_gate_db=gate_db,
    )
    return notes, backend, f"TorchFCPE F0 monophonic ({backend})"


def correct_guitar_solo_with_fcpe(
    notes: list[NoteEvent],
    f0_hz: np.ndarray,
    hop_sec: float = FCPE_HOP_SEC,
    onset_cluster_s: float = 0.045,
) -> tuple[list[NoteEvent], int]:
    """Cross-correct isolated monophonic First Guitar solo notes (±1st or ±12st) without touching chords."""
    f0 = np.asarray(f0_hz, dtype=np.float32).reshape(-1)
    if not notes or f0.size == 0 or hop_sec <= 0.0:
        return list(notes), 0

    poly_indices: set[int] = set()
    for i, ni in enumerate(notes):
        for j in range(i + 1, len(notes)):
            nj = notes[j]
            onset_close = abs(ni.start - nj.start) <= onset_cluster_s
            overlap = (min(ni.end, nj.end) - max(ni.start, nj.start)) > 0.025
            if onset_close or overlap:
                poly_indices.add(i)
                poly_indices.add(j)

    corrected_count = 0
    out: list[NoteEvent] = []
    for idx, note in enumerate(notes):
        if idx in poly_indices or (note.end - note.start) < 0.06:
            out.append(note)
            continue

        s_trim = note.start + 0.01 if (note.end - note.start) >= 0.08 else note.start
        e_trim = note.end - 0.01 if (note.end - note.start) >= 0.08 else note.end
        f0_i = max(0, int(round(s_trim / hop_sec)))
        f1_i = min(f0.size, max(f0_i + 1, int(round(e_trim / hop_sec))))
        seg = f0[f0_i:f1_i]
        voiced_seg = seg[(seg > 20.0) & np.isfinite(seg)]
        if seg.size == 0 or voiced_seg.size < max(2, int(round(0.60 * seg.size))):
            out.append(note)
            continue

        midi_vals = 69.0 + 12.0 * np.log2(voiced_seg / 440.0)
        if float(np.std(midi_vals)) > 0.65:
            out.append(note)
            continue

        fcpe_pitch = int(round(float(np.median(midi_vals))))
        diff = abs(fcpe_pitch - note.pitch)
        if diff in (1, 12) and 40 <= fcpe_pitch <= 88:
            corrected_count += 1
            out.append(
                NoteEvent(
                    pitch=fcpe_pitch,
                    start=note.start,
                    end=note.end,
                    velocity=note.velocity,
                    pan_score=note.pan_score,
                )
            )
        else:
            out.append(note)

    return out, corrected_count
