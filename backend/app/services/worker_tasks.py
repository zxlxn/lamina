from __future__ import annotations

import contextlib
import io
import os
import sys
import traceback
from pathlib import Path
from typing import Any

from app.schemas import STEM_NAMES, SeparationEngineId
from app.services.audio_metadata import probe_audio_metadata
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
    options: dict[str, Any],
    event_queue: Any,
) -> None:
    """Worker entrypoint executed in a spawned child process."""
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
                from app.services.music_analysis import analyze_bpm_and_key
                from app.services.separation import get_separation_engine

                engine_id: SeparationEngineId = options.get("engine", "htdemucs_6s")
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

                stem_paths = engine.separate(
                    audio_path=src_path,
                    output_dir=stems_dir,
                    on_progress=_emit_progress,
                    ffmpeg_bin=ffmpeg_bin,
                )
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
                    "stems": stem_urls,
                    "peaks": peaks,
                }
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
    finally:
        cleanup_worker_memory()
