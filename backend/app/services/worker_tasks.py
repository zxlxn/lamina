from __future__ import annotations

import contextlib
import inspect
import io
import os
import sys
import traceback
from pathlib import Path
from typing import Any

from app.config import (
    resolve_default_separation_engine,
    resolve_ffmpeg_bin,
    resolve_ffprobe_bin,
)
from app.schemas import MidiCleanOptions, STEM_NAMES, SeparationEngineId
from app.services.audio_metadata import probe_audio_metadata
from app.services.cache import CacheManager
from app.services.separation.base import cleanup_memory, compute_waveform_peaks


def cleanup_worker_memory() -> None:
    """Release Python and Apple Silicon MPS memory between heavy steps."""
    cleanup_memory()


def run_isolated_task(
    job_type: str,
    audio_path: str,
    sha256: str,
    cache_dir: str,
    ffmpeg_bin: str,
    ffprobe_bin: str,
    max_duration_seconds: float,
    basic_pitch_onnx_path: str,
    options: dict[str, Any],
    event_queue: Any,
    job_control_dir: str | None = None,
) -> None:
    """Worker entrypoint executed in a spawned child process."""
    os.environ.setdefault("PYTHONUTF8", "1")
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    ffmpeg_bin = resolve_ffmpeg_bin(ffmpeg_bin)
    ffprobe_bin = resolve_ffprobe_bin(ffprobe_bin)

    worker_pid = os.getpid()
    stderr_buffer = io.StringIO()

    event_queue.put(
        (
            "started",
            {
                "worker_pid": worker_pid,
                "stage": "worker_started",
                "progress": 5.0,
            },
        )
    )

    try:
        with contextlib.redirect_stderr(stderr_buffer):
            if job_type == "analyze_metadata":
                event_queue.put(
                    (
                        "progress",
                        {"progress": 40.0, "stage": "probing_header_in_worker"},
                    )
                )
                metadata = probe_audio_metadata(
                    Path(audio_path),
                    max_duration_seconds=max_duration_seconds,
                    ffprobe_bin=ffprobe_bin,
                )
                cleanup_worker_memory()
                event_queue.put(
                    (
                        "progress",
                        {"progress": 90.0, "stage": "finalizing_metadata"},
                    )
                )
                result = {
                    "sha256": sha256,
                    "worker_pid": worker_pid,
                    "metadata": metadata.model_dump(),
                }
                event_queue.put(
                    (
                        "succeeded",
                        {"worker_pid": worker_pid, "result": result},
                    )
                )
            elif job_type == "separate_stems":
                from app.services.instrument_detector import (
                    analyze_instrument_presence,
                )
                from app.services.music_analysis import (
                    analyze_bpm_and_key,
                    refine_music_analysis_from_stems,
                )
                from app.services.separation import get_separation_engine
                from app.services.separation.guitar_stereo_split import (
                    split_stereo_guitar_audio,
                )

                engine_id: SeparationEngineId = (
                    options.get("engine") or resolve_default_separation_engine()
                )
                src_path = Path(audio_path)

                event_queue.put(
                    (
                        "progress",
                        {"progress": 15.0, "stage": "analyzing_bpm_key"},
                    )
                )
                music_info = analyze_bpm_and_key(src_path, ffmpeg_bin=ffmpeg_bin)
                cleanup_worker_memory()

                engine = get_separation_engine(engine_id)
                stems_dir = Path(cache_dir) / sha256 / "stems" / engine_id

                def _emit_progress(pct: float, stage: str) -> None:
                    event_queue.put(
                        (
                            "progress",
                            {"progress": float(pct), "stage": stage},
                        )
                    )

                def _emit_unit_progress(
                    pct: float,
                    stage: str,
                    done_units: int,
                    total_units: int,
                    post_seconds: float = 4.0,
                ) -> None:
                    event_queue.put(
                        (
                            "progress",
                            {
                                "progress": float(pct),
                                "stage": stage,
                                "done_units": int(done_units),
                                "total_units": int(total_units),
                                "post_seconds": float(post_seconds),
                            },
                        )
                    )

                sep_kwargs: dict[str, Any] = {
                    "audio_path": src_path,
                    "output_dir": stems_dir,
                    "on_progress": _emit_progress,
                    "ffmpeg_bin": ffmpeg_bin,
                }
                if "on_unit_progress" in inspect.signature(engine.separate).parameters:
                    sep_kwargs["on_unit_progress"] = _emit_unit_progress

                stem_paths = engine.separate(**sep_kwargs)
                cleanup_worker_memory()

                # Detect stem presence (vocal/piano bleed filter) & guitar count (0/1/2)
                instrument_presence = analyze_instrument_presence(
                    stem_paths, ffmpeg_bin=ffmpeg_bin
                )
                cleanup_worker_memory()

                # Stage-2 stem-based BPM/beat-grid & tuning-aware key refinement
                try:
                    refined = refine_music_analysis_from_stems(
                        stem_paths, ffmpeg_bin=ffmpeg_bin
                    )
                    if refined.bpm > 0.0 or refined.beat_times:
                        music_info = refined
                except Exception:
                    pass
                cleanup_worker_memory()

                # 3-Zone Stereo Guitar 1 / Guitar 2 separation (skipped automatically if guitar_count < 2)
                guitar_stems: dict[str, str] = {}
                guitar_peaks: dict[str, list[float]] = {}
                guitar_lead_side = "left"
                guitar_center_solo_ratio = 0.0
                try:
                    g_split = split_stereo_guitar_audio(
                        stem_paths["guitar"],
                        stems_dir,
                        ffmpeg_bin=ffmpeg_bin,
                        guitar_count=instrument_presence.guitar_count,
                    )
                    guitar_lead_side = g_split.lead_side
                    guitar_center_solo_ratio = g_split.center_solo_ratio
                    if (
                        g_split.is_stereo_split
                        and g_split.guitar_left_path is not None
                        and g_split.guitar_right_path is not None
                    ):
                        guitar_stems["guitar_1"] = (
                            f"/api/audio/{sha256}/stems/guitar_1?engine={engine_id}"
                        )
                        guitar_stems["guitar_2"] = (
                            f"/api/audio/{sha256}/stems/guitar_2?engine={engine_id}"
                        )
                        guitar_peaks["guitar_1"] = compute_waveform_peaks(
                            g_split.guitar_left_path, num_bins=240
                        )
                        guitar_peaks["guitar_2"] = compute_waveform_peaks(
                            g_split.guitar_right_path, num_bins=240
                        )
                except Exception:
                    guitar_stems = {}
                    guitar_peaks = {}
                cleanup_worker_memory()

                event_queue.put(
                    (
                        "progress",
                        {"progress": 92.0, "stage": "computing_peaks"},
                    )
                )
                peaks: dict[str, list[float]] = {}
                stem_urls: dict[str, str] = {}
                for stem in STEM_NAMES:
                    stem_file = stem_paths[stem]
                    peaks[stem] = compute_waveform_peaks(stem_file, num_bins=240)
                    stem_urls[stem] = (
                        f"/api/audio/{sha256}/stems/{stem}?engine={engine_id}"
                    )
                cleanup_worker_memory()

                result = {
                    "sha256": sha256,
                    "engine": engine_id,
                    "worker_pid": worker_pid,
                    "bpm": music_info.bpm,
                    "key_tonic": music_info.key_tonic,
                    "key_mode": music_info.key_mode,
                    "key_label": music_info.key_label,
                    "key_confidence": music_info.key_confidence,
                    "beat_times": music_info.beat_times,
                    "downbeat_times": music_info.downbeat_times,
                    "downbeat_offset": music_info.downbeat_offset,
                    "tuning_cents": music_info.tuning_cents,
                    "instrument_presence": instrument_presence.model_dump(),
                    "guitar_mix_archetype": instrument_presence.guitar_mix_archetype,
                    "guitar_lead_side": guitar_lead_side,
                    "guitar_center_solo_ratio": guitar_center_solo_ratio,
                    "stems": stem_urls,
                    "peaks": peaks,
                }
                if getattr(engine, "fallback_used", False):
                    result["fallback_engine"] = "htdemucs_6s"
                    result["fallback_reason"] = getattr(engine, "fallback_reason", None)
                if guitar_stems:
                    result["guitar_stems"] = guitar_stems
                    result["guitar_peaks"] = guitar_peaks
                event_queue.put(
                    (
                        "succeeded",
                        {"worker_pid": worker_pid, "result": result},
                    )
                )
            elif job_type == "transcribe_midi":
                from app.services.midi import (
                    JobPausedException,
                    compute_midi_options_hash,
                    run_midi_transcription_pipeline,
                )

                midi_opts = MidiCleanOptions.model_validate(options)
                cache = CacheManager(Path(cache_dir))
                stem_paths = cache.get_all_stem_paths(
                    sha256, midi_opts.separation_engine
                )
                if stem_paths is None:
                    raise FileNotFoundError(
                        f"Separated stems not found for sha256={sha256}, "
                        f"engine={midi_opts.separation_engine}"
                    )

                sep_meta = cache.get_job_result(
                    sha256, f"separate_stems__{midi_opts.separation_engine}"
                ) or {}
                bpm = float(sep_meta.get("bpm") or 120.0)
                key_tonic = str(sep_meta.get("key_tonic") or "C")
                key_mode = (
                    "minor" if sep_meta.get("key_mode") == "minor" else "major"
                )
                key_label = str(sep_meta.get("key_label") or f"{key_tonic} {key_mode}")
                beat_times = [float(b) for b in (sep_meta.get("beat_times") or [])]
                downbeat_times = [float(d) for d in (sep_meta.get("downbeat_times") or [])]
                downbeat_offset = float(sep_meta.get("downbeat_offset") or 0.0)
                instrument_presence = sep_meta.get("instrument_presence")
                guitar_lead_side = sep_meta.get("guitar_lead_side")

                options_hash = compute_midi_options_hash(midi_opts)
                midi_dir = cache.get_midi_dir(sha256, options_hash)

                checkpoint_path = (
                    Path(job_control_dir) / "checkpoint.json"
                    if job_control_dir
                    else None
                )
                pause_flag_path = (
                    Path(job_control_dir) / "pause.flag"
                    if job_control_dir
                    else None
                )
                last_progress = {"value": 10.0}

                def _emit_midi_progress(pct: float, stage: str) -> None:
                    last_progress["value"] = float(pct)
                    event_queue.put(
                        (
                            "progress",
                            {"progress": float(pct), "stage": stage},
                        )
                    )

                def _emit_midi_unit_progress(
                    pct: float,
                    stage: str,
                    done_units: int,
                    total_units: int,
                    post_seconds: float = 4.0,
                ) -> None:
                    last_progress["value"] = float(pct)
                    event_queue.put(
                        (
                            "progress",
                            {
                                "progress": float(pct),
                                "stage": stage,
                                "done_units": int(done_units),
                                "total_units": int(total_units),
                                "post_seconds": float(post_seconds),
                            },
                        )
                    )

                try:
                    _emit_midi_progress(8.0, "loading_dettato_model")
                    result = run_midi_transcription_pipeline(
                        sha256=sha256,
                        stem_paths=stem_paths,
                        midi_dir=midi_dir,
                        options=midi_opts,
                        bpm=bpm,
                        key_tonic=key_tonic,
                        key_mode=key_mode,
                        key_label=key_label,
                        onnx_model_path=Path(basic_pitch_onnx_path),
                        ffmpeg_bin=ffmpeg_bin,
                        on_progress=_emit_midi_progress,
                        on_unit_progress=_emit_midi_unit_progress,
                        beat_times=beat_times,
                        downbeat_times=downbeat_times,
                        downbeat_offset=downbeat_offset,
                        checkpoint_path=checkpoint_path,
                        pause_flag_path=pause_flag_path,
                        instrument_presence=instrument_presence,
                        guitar_lead_side=guitar_lead_side,
                    )
                except JobPausedException:
                    cleanup_worker_memory()
                    event_queue.put(
                        (
                            "paused",
                            {
                                "worker_pid": worker_pid,
                                "progress": last_progress["value"],
                                "stage": "paused",
                            },
                        )
                    )
                    return

                result["worker_pid"] = worker_pid
                event_queue.put(
                    (
                        "succeeded",
                        {"worker_pid": worker_pid, "result": result},
                    )
                )
            elif job_type == "echo_check":
                event_queue.put(
                    (
                        "progress",
                        {"progress": 50.0, "stage": "running_echo_check"},
                    )
                )
                sleep_sec = float(options.get("sleep_seconds") or 0.0)
                if sleep_sec > 0.0:
                    import time

                    time.sleep(min(30.0, sleep_sec))
                if options.get("simulate_error"):
                    print(
                        "echo_check diagnostic stderr: simulated failure requested",
                        file=sys.stderr,
                    )
                    raise RuntimeError("Simulated worker failure for verification")
                result = {
                    "echo": sha256,
                    "worker_pid": worker_pid,
                    "options": options,
                }
                event_queue.put(
                    (
                        "succeeded",
                        {"worker_pid": worker_pid, "result": result},
                    )
                )
            else:
                raise ValueError(f"Unsupported job_type: {job_type}")
    except Exception as exc:
        tb_text = traceback.format_exc()
        captured = stderr_buffer.getvalue().strip()
        combined_stderr = "\n".join(part for part in (captured, tb_text) if part)
        event_queue.put(
            (
                "failed",
                {
                    "worker_pid": worker_pid,
                    "error": f"{type(exc).__name__}: {exc}",
                    "stderr": combined_stderr,
                },
            )
        )
    except BaseException as exc:
        tb_text = traceback.format_exc()
        captured = stderr_buffer.getvalue().strip()
        combined_stderr = "\n".join(part for part in (captured, tb_text) if part)
        try:
            event_queue.put(
                (
                    "failed",
                    {
                        "worker_pid": worker_pid,
                        "error": f"{type(exc).__name__}: {exc}",
                        "stderr": combined_stderr,
                    },
                )
            )
        except Exception:
            pass
        raise
    finally:
        cleanup_worker_memory()
        try:
            event_queue.close()
            event_queue.join_thread()
        except Exception:
            pass
