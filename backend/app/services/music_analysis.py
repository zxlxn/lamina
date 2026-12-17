from __future__ import annotations

import gc
import importlib.util
import logging
import os
import subprocess
from pathlib import Path
from typing import Literal, Mapping

import librosa
import numpy as np
import soundfile as sf

from app.config import resolve_ffmpeg_bin, resolve_torch_device, subprocess_hidden_kwargs
from app.schemas import MusicAnalysisResult

logger = logging.getLogger(__name__)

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

# Temperley (1999) key profiles
_TEMPERLEY_MAJOR = np.array(
    [5.0, 2.0, 3.5, 2.0, 4.5, 4.0, 2.0, 4.5, 2.0, 3.5, 1.5, 4.0],
    dtype=np.float64,
)
_TEMPERLEY_MINOR = np.array(
    [5.0, 2.0, 3.5, 4.5, 2.0, 4.0, 2.0, 4.5, 3.5, 2.0, 1.5, 4.0],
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


def normalize_octave_bpm(
    bpm: float,
    low: float = 70.0,
    high: float = 180.0,
) -> float:
    """Fold half-time (<70) or double-time (>180) BPM into musical range [70, 180]."""
    val = float(bpm)
    if np.isnan(val) or val <= 0.0:
        return 0.0
    while val < low:
        val *= 2.0
    while val > high:
        val *= 0.5
    return val


def _adjust_beat_times_for_octave(
    beat_times: list[float],
    raw_bpm: float,
    norm_bpm: float,
) -> list[float]:
    if not beat_times or raw_bpm <= 0.0 or norm_bpm <= 0.0:
        return beat_times
    ratio = norm_bpm / raw_bpm
    adjusted = list(beat_times)
    while ratio >= 1.8:
        doubled: list[float] = []
        for idx in range(len(adjusted) - 1):
            t0 = adjusted[idx]
            t1 = adjusted[idx + 1]
            doubled.append(t0)
            doubled.append(0.5 * (t0 + t1))
        doubled.append(adjusted[-1])
        adjusted = doubled
        ratio *= 0.5
    while ratio <= 0.55 and len(adjusted) >= 2:
        adjusted = adjusted[::2]
        ratio *= 2.0
    return [round(float(t), 4) for t in adjusted]


def _mix_weighted_stems(
    stem_paths: Mapping[str, Path],
    weights: list[tuple[str, float]],
    target_sr: int,
    max_seconds: float,
    ffmpeg_bin: str,
) -> np.ndarray | None:
    loaded: list[tuple[np.ndarray, float]] = []
    for name, w in weights:
        p = stem_paths.get(name)
        if p is None or not p.exists():
            continue
        arr, _sr = _load_mono_for_analysis(
            p,
            target_sr=target_sr,
            max_seconds=max_seconds,
            ffmpeg_bin=ffmpeg_bin,
        )
        if arr.size > 0:
            loaded.append((arr, w))
    if not loaded:
        return None
    min_len = min(arr.size for arr, _ in loaded)
    if min_len <= 0:
        return None
    mixed = np.zeros(min_len, dtype=np.float32)
    weight_sum = sum(w for _, w in loaded) or 1.0
    for arr, w in loaded:
        mixed += arr[:min_len] * (w / weight_sum)
    return mixed


def analyze_bpm_and_key(
    audio_path: Path,
    ffmpeg_bin: str = "ffmpeg",
) -> MusicAnalysisResult:
    """Fast 1st-pass BPM and musical key estimation on full mix (up to 120s)."""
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

        tempo_raw, beat_frames = librosa.beat.beat_track(y=y, sr=sr)
        if isinstance(tempo_raw, np.ndarray):
            bpm_val = float(tempo_raw.flat[0]) if tempo_raw.size > 0 else 0.0
        else:
            bpm_val = float(tempo_raw)
        if np.isnan(bpm_val) or bpm_val < 0.0:
            bpm_val = 0.0
        norm_bpm = normalize_octave_bpm(bpm_val) if bpm_val > 0.0 else 0.0
        raw_beats = (
            librosa.frames_to_time(beat_frames, sr=sr).tolist()
            if len(beat_frames) > 0
            else []
        )
        beat_times = _adjust_beat_times_for_octave(raw_beats, bpm_val, norm_bpm)
        downbeat_offset = round(float(beat_times[0]), 4) if beat_times else 0.0

        try:
            chroma = librosa.feature.chroma_cqt(y=y, sr=sr)
        except Exception:
            chroma = librosa.feature.chroma_stft(y=y, sr=sr)

        chroma_mean = np.mean(chroma, axis=1)
        best_corr = -1.0
        best_tonic = "C"
        best_mode: Literal["major", "minor"] = "major"

        for idx, tonic in enumerate(_PITCH_CLASSES):
            major_corr = 0.5 * _corrcoef_safe(
                chroma_mean, np.roll(_MAJOR_PROFILE, idx)
            ) + 0.5 * _corrcoef_safe(chroma_mean, np.roll(_TEMPERLEY_MAJOR, idx))
            if major_corr > best_corr:
                best_corr = major_corr
                best_tonic = tonic
                best_mode = "major"

            minor_corr = 0.5 * _corrcoef_safe(
                chroma_mean, np.roll(_MINOR_PROFILE, idx)
            ) + 0.5 * _corrcoef_safe(chroma_mean, np.roll(_TEMPERLEY_MINOR, idx))
            if minor_corr > best_corr:
                best_corr = minor_corr
                best_tonic = tonic
                best_mode = "minor"

        confidence = max(0.0, min(1.0, (best_corr + 1.0) / 2.0))
        return MusicAnalysisResult(
            bpm=round(norm_bpm, 1),
            key_tonic=best_tonic,
            key_mode=best_mode,
            key_label=f"{best_tonic} {best_mode}",
            key_confidence=round(confidence, 3),
            beat_times=beat_times,
            downbeat_offset=downbeat_offset,
            tuning_cents=0.0,
        )
    finally:
        del y, chroma
        gc.collect()


def _track_beats_with_beat_this(
    rhythm_y: np.ndarray,
    sr: int,
) -> tuple[list[float], list[float]] | None:
    """Estimate beats and bar downbeats with CPJKU Beat This! (MIT, dbn=False)."""
    if rhythm_y.size == 0 or importlib.util.find_spec("beat_this") is None:
        return None
    tracker = None
    try:
        import torch
        from beat_this.inference import Audio2Beats

        hub_dir = Path(os.environ.get("LAMINA_TMP_DIR", "tmp")) / "models" / "torch_hub"
        hub_dir.mkdir(parents=True, exist_ok=True)
        torch.hub.set_dir(str(hub_dir))

        device = resolve_torch_device()
        try:
            tracker = Audio2Beats(checkpoint_path="final0", device=device, dbn=False)
            beats, downbeats = tracker(rhythm_y, sr)
        except Exception:
            if device != "cpu":
                tracker = Audio2Beats(checkpoint_path="final0", device="cpu", dbn=False)
                beats, downbeats = tracker(rhythm_y, sr)
            else:
                raise

        clean_beats = sorted(
            round(float(b), 4) for b in beats if np.isfinite(b) and float(b) >= 0.0
        )
        clean_downbeats = sorted(
            round(float(d), 4) for d in downbeats if np.isfinite(d) and float(d) >= 0.0
        )
        if len(clean_beats) < 2 and len(clean_downbeats) < 2:
            return None
        return clean_beats, clean_downbeats
    except Exception as exc:
        logger.warning(
            "Beat This! tracking failed (%s: %s); falling back to librosa",
            type(exc).__name__,
            exc,
        )
        return None
    finally:
        del tracker
        gc.collect()


def refine_music_analysis_from_stems(
    stem_paths: Mapping[str, Path],
    ffmpeg_bin: str = "ffmpeg",
    max_seconds: float = 240.0,
) -> MusicAnalysisResult:
    """Stage-2 high-precision BPM/beat-grid + Beat This! downbeats + tuning-aware Key analysis."""
    sr = 22050
    hop_length = 512
    rhythm_y: np.ndarray | None = None
    harm_y: np.ndarray | None = None
    bass_y: np.ndarray | None = None
    harm_chroma: np.ndarray | None = None
    bass_chroma: np.ndarray | None = None

    try:
        # 1) Rhythm BPM + Beat Grid + Downbeats from drums + bass stems
        rhythm_y = _mix_weighted_stems(
            stem_paths,
            [("drums", 0.65), ("bass", 0.35)],
            target_sr=sr,
            max_seconds=max_seconds,
            ffmpeg_bin=ffmpeg_bin,
        )
        if rhythm_y is None:
            rhythm_y = _mix_weighted_stems(
                stem_paths,
                [("guitar", 0.5), ("piano", 0.5), ("other", 0.3)],
                target_sr=sr,
                max_seconds=max_seconds,
                ffmpeg_bin=ffmpeg_bin,
            )

        beat_times: list[float] = []
        downbeat_times: list[float] = []
        downbeat_offset = 0.0
        bpm_val = 0.0

        if rhythm_y is not None and rhythm_y.size > 0:
            bt_result = _track_beats_with_beat_this(rhythm_y, sr)
            if bt_result is not None:
                bt_beats, bt_downbeats = bt_result
                raw_bpm = 0.0
                if len(bt_beats) >= 3:
                    ibis = np.diff(bt_beats)
                    valid_ibis = ibis[ibis > 0.15]
                    if valid_ibis.size > 0:
                        raw_bpm = 60.0 / float(np.median(valid_ibis))
                elif len(bt_downbeats) >= 2:
                    bar_ibis = np.diff(bt_downbeats)
                    valid_bar_ibis = bar_ibis[bar_ibis > 0.6]
                    if valid_bar_ibis.size > 0:
                        raw_bpm = (4.0 * 60.0) / float(np.median(valid_bar_ibis))

                bpm_val = normalize_octave_bpm(raw_bpm) if raw_bpm > 0.0 else 0.0
                beat_times = _adjust_beat_times_for_octave(bt_beats, raw_bpm, bpm_val)
                downbeat_times = bt_downbeats
                if downbeat_times:
                    downbeat_offset = round(float(downbeat_times[0]), 4)
                elif beat_times:
                    downbeat_offset = round(float(beat_times[0]), 4)
            else:
                onset_env = librosa.onset.onset_strength(
                    y=rhythm_y, sr=sr, hop_length=hop_length
                )
                tempo_raw, beat_frames = librosa.beat.beat_track(
                    onset_envelope=onset_env,
                    sr=sr,
                    hop_length=hop_length,
                    trim=False,
                )
                if isinstance(tempo_raw, np.ndarray):
                    raw_bpm = float(tempo_raw.flat[0]) if tempo_raw.size > 0 else 0.0
                else:
                    raw_bpm = float(tempo_raw)

                raw_beats = (
                    librosa.frames_to_time(
                        beat_frames, sr=sr, hop_length=hop_length
                    ).tolist()
                    if len(beat_frames) > 0
                    else []
                )
                if len(raw_beats) >= 3:
                    ibis = np.diff(raw_beats)
                    valid_ibis = ibis[ibis > 0.15]
                    if valid_ibis.size > 0:
                        med_ibi = float(np.median(valid_ibis))
                        if med_ibi > 0.0:
                            raw_bpm = 60.0 / med_ibi

                bpm_val = normalize_octave_bpm(raw_bpm) if raw_bpm > 0.0 else 0.0
                beat_times = _adjust_beat_times_for_octave(raw_beats, raw_bpm, bpm_val)

                if len(beat_frames) > 0 and onset_env.size > 0:
                    first_four = beat_frames[:4]
                    strongest_idx = int(
                        max(
                            range(len(first_four)),
                            key=lambda i: float(
                                onset_env[min(onset_env.size - 1, int(first_four[i]))]
                            ),
                        )
                    )
                    downbeat_offset = round(
                        float(
                            librosa.frames_to_time(
                                int(first_four[strongest_idx]),
                                sr=sr,
                                hop_length=hop_length,
                            )
                        ),
                        4,
                    )
                    if beat_times:
                        start_idx = min(strongest_idx, len(beat_times) - 1)
                        downbeat_times = [
                            round(float(b), 4) for b in beat_times[start_idx::4]
                        ]
                elif beat_times:
                    downbeat_offset = round(float(beat_times[0]), 4)
                    downbeat_times = [round(float(b), 4) for b in beat_times[::4]]

        # 2) Key from harmonic stems (guitar + piano + bass, excluding drums & vocals)
        harm_y = _mix_weighted_stems(
            stem_paths,
            [("guitar", 0.40), ("piano", 0.40), ("bass", 0.20)],
            target_sr=sr,
            max_seconds=max_seconds,
            ffmpeg_bin=ffmpeg_bin,
        )
        if harm_y is None:
            harm_y = _mix_weighted_stems(
                stem_paths,
                [("other", 0.5), ("vocals", 0.5)],
                target_sr=sr,
                max_seconds=max_seconds,
                ffmpeg_bin=ffmpeg_bin,
            )

        tuning_cents = 0.0
        best_score = -2.0
        best_corr = 0.0
        best_tonic = "C"
        best_mode: Literal["major", "minor"] = "major"

        if harm_y is not None and harm_y.size > 0:
            try:
                tuning_bins = float(librosa.estimate_tuning(y=harm_y, sr=sr))
            except Exception:
                tuning_bins = 0.0
            if np.isnan(tuning_bins):
                tuning_bins = 0.0
            tuning_cents = round(tuning_bins * 100.0, 1)

            try:
                harm_chroma = librosa.feature.chroma_cqt(
                    y=harm_y,
                    sr=sr,
                    hop_length=hop_length,
                    tuning=tuning_bins,
                )
            except Exception:
                harm_chroma = librosa.feature.chroma_stft(
                    y=harm_y,
                    sr=sr,
                    hop_length=hop_length,
                )

            chroma_mean = np.mean(harm_chroma, axis=1)

            # Bass root weighting on strong beats + intro/cadence segments
            bass_root_vec = np.zeros(12, dtype=np.float64)
            bass_path = stem_paths.get("bass")
            if bass_path is not None and bass_path.exists():
                bass_y, _ = _load_mono_for_analysis(
                    bass_path,
                    target_sr=sr,
                    max_seconds=max_seconds,
                    ffmpeg_bin=ffmpeg_bin,
                )
                if bass_y.size > 0:
                    try:
                        bass_chroma = librosa.feature.chroma_cqt(
                            y=bass_y,
                            sr=sr,
                            hop_length=hop_length,
                            tuning=tuning_bins,
                        )
                    except Exception:
                        bass_chroma = librosa.feature.chroma_stft(
                            y=bass_y,
                            sr=sr,
                            hop_length=hop_length,
                        )
                    n_frames = bass_chroma.shape[1]
                    if n_frames > 0:
                        frame_weights = np.ones(n_frames, dtype=np.float64)
                        intro_end = max(1, int(round(n_frames * 0.15)))
                        cadence_start = max(0, int(round(n_frames * 0.85)))
                        frame_weights[:intro_end] += 1.25
                        frame_weights[cadence_start:] += 1.50
                        if beat_times or downbeat_times:
                            frame_times = librosa.frames_to_time(
                                np.arange(n_frames), sr=sr, hop_length=hop_length
                            )
                            if beat_times:
                                beat_arr = np.asarray(beat_times, dtype=np.float64)
                                nearest_dist = np.min(
                                    np.abs(frame_times[:, None] - beat_arr[None, :]),
                                    axis=1,
                                )
                                frame_weights[nearest_dist <= 0.08] += 1.25
                            if downbeat_times:
                                db_arr = np.asarray(downbeat_times, dtype=np.float64)
                                nearest_db = np.min(
                                    np.abs(frame_times[:, None] - db_arr[None, :]),
                                    axis=1,
                                )
                                frame_weights[nearest_db <= 0.08] += 1.50
                        weighted_bass = np.sum(
                            bass_chroma * frame_weights[None, :], axis=1
                        )
                        denom = float(np.sum(weighted_bass))
                        if denom > 1e-8:
                            bass_root_vec = weighted_bass / denom

            for idx, tonic in enumerate(_PITCH_CLASSES):
                ks_maj = _corrcoef_safe(chroma_mean, np.roll(_MAJOR_PROFILE, idx))
                tp_maj = _corrcoef_safe(chroma_mean, np.roll(_TEMPERLEY_MAJOR, idx))
                corr_maj = 0.5 * ks_maj + 0.5 * tp_maj
                score_maj = 0.45 * ks_maj + 0.45 * tp_maj + 0.15 * float(bass_root_vec[idx])
                if score_maj > best_score:
                    best_score = score_maj
                    best_corr = corr_maj
                    best_tonic = tonic
                    best_mode = "major"

                ks_min = _corrcoef_safe(chroma_mean, np.roll(_MINOR_PROFILE, idx))
                tp_min = _corrcoef_safe(chroma_mean, np.roll(_TEMPERLEY_MINOR, idx))
                corr_min = 0.5 * ks_min + 0.5 * tp_min
                score_min = 0.45 * ks_min + 0.45 * tp_min + 0.15 * float(bass_root_vec[idx])
                if score_min > best_score:
                    best_score = score_min
                    best_corr = corr_min
                    best_tonic = tonic
                    best_mode = "minor"

        confidence = max(0.0, min(1.0, (best_corr + 1.0) / 2.0))
        return MusicAnalysisResult(
            bpm=round(bpm_val, 1),
            key_tonic=best_tonic,
            key_mode=best_mode,
            key_label=f"{best_tonic} {best_mode}",
            key_confidence=round(confidence, 3),
            beat_times=beat_times,
            downbeat_times=downbeat_times,
            downbeat_offset=downbeat_offset,
            tuning_cents=tuning_cents,
        )
    finally:
        del rhythm_y, harm_y, bass_y, harm_chroma, bass_chroma
        gc.collect()
