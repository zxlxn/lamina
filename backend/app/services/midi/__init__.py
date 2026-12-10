from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Callable, Literal

from app.schemas import (
    MidiBackendType,
    MidiCleanOptions,
    MidiEngineInfo,
    MidiTrackName,
    StemName,
)
from app.services.midi.cleaner import (
    NO_DEFAULT_KEY_SNAP_TRACKS,
    clean_notes,
)
from app.services.midi.dettato_transcriber import (
    DETTATO_SR,
    DettatoPitchedTranscriber,
    count_active_chunks,
    is_dettato_available,
    load_mono_16k,
)
from app.services.midi.drum_transcriber import transcribe_drums
from app.services.midi.exporter import (
    GM_PROGRAMS,
    write_multitrack_midi,
    write_notes_json,
    write_single_track_midi,
)
from app.services.midi.guitar_preprocess import (
    merge_sustain_notes,
    preprocess_guitar_audio,
)
from app.services.midi.multi_guitar_split import split_guitar_notes
from app.services.midi.pitched_transcriber import transcribe_pitched
from app.services.midi.types import NoteEvent
from app.services.separation.base import cleanup_memory

ProgressCallback = Callable[[float, str], None]
UnitProgressCallback = Callable[[float, str, int, int, float], None]
DETTATO_PRECISION_STEMS: set[StemName] = {"vocals", "guitar", "bass", "piano"}


def list_midi_engines() -> list[MidiEngineInfo]:
    dettato_ready = is_dettato_available()
    return [
        MidiEngineInfo(
            id="dettato",
            available=dettato_ready,
            detail=(
                "Dettato HD (Stage 1 Transcriber + Stage 2 Evidence, 30s MPS chunked)"
                if dettato_ready
                else "dettato package is not installed"
            ),
        ),
        MidiEngineInfo(
            id="basic_pitch",
            available=True,
            detail="Basic Pitch ONNX (CoreML/CPU) with DSP Pitch Fallback",
        ),
    ]


def compute_midi_options_hash(options: MidiCleanOptions) -> str:
    canonical = json.dumps(options.model_dump(), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


def run_midi_transcription_pipeline(
    sha256: str,
    stem_paths: dict[StemName, Path],
    midi_dir: Path,
    options: MidiCleanOptions,
    bpm: float,
    key_tonic: str,
    key_mode: Literal["major", "minor"],
    key_label: str,
    onnx_model_path: Path | None = None,
    ffmpeg_bin: str = "ffmpeg",
    on_progress: ProgressCallback | None = None,
    on_unit_progress: UnitProgressCallback | None = None,
) -> dict[str, Any]:
    """Transcribe all 6 stems (Dettato HD for lead stems + fast Basic Pitch for other), split & clean."""
    options_hash = compute_midi_options_hash(options)
    midi_dir.mkdir(parents=True, exist_ok=True)

    raw_tracks: dict[MidiTrackName, list[NoteEvent]] = {}
    backends_used: list[MidiBackendType] = []
    backend_details: list[str] = []
    guitar_split_stats: dict[str, Any] = {}

    pitched_steps: list[tuple[StemName, float, float, str]] = [
        ("vocals", 12.0, 27.0, "transcribing_vocals"),
        ("guitar", 27.0, 44.0, "transcribing_guitar"),
        ("bass", 47.0, 60.0, "transcribing_bass"),
        ("piano", 60.0, 74.0, "transcribing_piano"),
        ("other", 74.0, 81.0, "transcribing_other"),
    ]

    force_dsp = os.environ.get("LAMINA_FORCE_DSP_MIDI") == "1"
    use_dettato = (
        options.midi_engine == "dettato"
        and not force_dsp
        and is_dettato_available()
    )
    dettato_runner: DettatoPitchedTranscriber | None = None
    dettato_load_error: str | None = None
    total_infer_chunks = 0
    inferred_done = 0

    if use_dettato:
        if on_progress:
            on_progress(10.0, "loading_dettato_model")
        try:
            dettato_runner = DettatoPitchedTranscriber()
            dettato_runner.load_models()
        except Exception as exc:
            dettato_load_error = f"Dettato failed to load ({type(exc).__name__}: {exc}); fell back to Basic Pitch/DSP"
            if dettato_runner is not None:
                dettato_runner.close()
            dettato_runner = None

    try:
        if dettato_runner is not None:
            for stem, _ps, _pe, _st in pitched_steps:
                if stem not in DETTATO_PRECISION_STEMS:
                    continue
                y_scan = load_mono_16k(stem_paths[stem], ffmpeg_bin=ffmpeg_bin)
                if stem == "guitar" and options.guitar_de_distortion:
                    y_scan = preprocess_guitar_audio(y_scan, sr=DETTATO_SR)
                total_infer_chunks += count_active_chunks(y_scan, sr=DETTATO_SR)
                del y_scan
            if on_unit_progress and total_infer_chunks > 0:
                on_unit_progress(12.0, "transcribing_vocals", 0, total_infer_chunks, 4.0)

        for stem, p_start, p_end, stage in pitched_steps:
            if on_progress:
                on_progress(p_start, stage)

            preloaded_guitar: tuple[Any, int] | None = None
            if stem == "guitar" and options.guitar_de_distortion:
                if on_progress:
                    on_progress(p_start, "preprocessing_guitar")
                y_g16 = load_mono_16k(stem_paths["guitar"], ffmpeg_bin=ffmpeg_bin)
                y_g16 = preprocess_guitar_audio(y_g16, sr=DETTATO_SR)
                preloaded_guitar = (y_g16, DETTATO_SR)

            if dettato_runner is not None and stem in DETTATO_PRECISION_STEMS:
                if preloaded_guitar is not None:
                    y_arr, sr_val = preloaded_guitar
                else:
                    y_arr = load_mono_16k(stem_paths[stem], ffmpeg_bin=ffmpeg_bin)
                    sr_val = DETTATO_SR

                def _on_dettato_chunk(
                    _idx: int,
                    _tot: int,
                    c_stage: str,
                    was_inferred: bool,
                ) -> None:
                    nonlocal inferred_done
                    if not was_inferred:
                        return
                    inferred_done += 1
                    if on_unit_progress and total_infer_chunks > 0:
                        unit_pct = 12.0 + min(1.0, inferred_done / total_infer_chunks) * 62.0
                        on_unit_progress(
                            round(unit_pct, 1),
                            c_stage,
                            inferred_done,
                            total_infer_chunks,
                            4.0,
                        )

                notes, backend, detail = dettato_runner.transcribe_array(
                    y_arr,
                    sr=sr_val,
                    stem_name=stem,
                    on_progress=on_progress,
                    progress_range=(p_start, p_end),
                    on_chunk_done=_on_dettato_chunk,
                )
                del y_arr
            else:
                notes, backend, detail = transcribe_pitched(
                    audio_path=stem_paths[stem],
                    stem_name=stem,
                    onnx_model_path=onnx_model_path,
                    ffmpeg_bin=ffmpeg_bin,
                    preloaded_audio=preloaded_guitar,
                )
                if stem == "other" and dettato_runner is not None:
                    detail = f"Fast other-stem pass | {detail}"
                elif dettato_load_error:
                    detail = f"{dettato_load_error} | {detail}"

            del preloaded_guitar
            backends_used.append(backend)
            backend_details.append(f"{stem}: {detail}")

            if stem == "guitar" and options.sustain_merge_gap_ms > 0:
                notes = merge_sustain_notes(
                    notes, max_gap_ms=options.sustain_merge_gap_ms
                )

            if stem == "guitar" and options.multi_guitar_split:
                if on_progress:
                    on_progress(45.0, "splitting_multi_guitar")
                lead_notes, rhythm_notes, guitar_split_stats = split_guitar_notes(
                    notes,
                    audio_path=stem_paths["guitar"],
                    ffmpeg_bin=ffmpeg_bin,
                )
                raw_tracks["guitar_lead"] = lead_notes
                raw_tracks["guitar_rhythm"] = rhythm_notes
            else:
                raw_tracks[stem] = notes
            cleanup_memory()
    finally:
        if dettato_runner is not None:
            dettato_runner.close()

    if on_progress:
        on_progress(82.0, "transcribing_drums")
    raw_tracks["drums"] = transcribe_drums(
        stem_paths["drums"],
        ffmpeg_bin=ffmpeg_bin,
    )
    cleanup_memory()

    if on_progress:
        on_progress(90.0, "cleaning_midi")

    cleaned_tracks: dict[MidiTrackName, list[NoteEvent]] = {}
    track_summaries: list[dict[str, Any]] = []

    for track_name, raw_notes in raw_tracks.items():
        is_drum = track_name == "drums"
        if is_drum:
            effective_key_snap = False
        elif track_name in NO_DEFAULT_KEY_SNAP_TRACKS:
            effective_key_snap = options.key_snap_guitar_bass
        else:
            effective_key_snap = options.key_snap

        cleaned, stats = clean_notes(
            notes=raw_notes,
            bpm=bpm,
            key_tonic=key_tonic,
            key_mode=key_mode,
            ghost_note_cut=options.ghost_note_cut,
            ghost_note_min_ms=options.ghost_note_min_ms,
            quantize=options.quantize,
            key_snap=effective_key_snap,
            is_drum=is_drum,
            track_name=track_name,
        )
        cleaned_tracks[track_name] = cleaned

        single_path = midi_dir / f"{track_name}.mid"
        write_single_track_midi(
            notes=cleaned,
            track_name=track_name,
            bpm=bpm,
            output_path=single_path,
        )

        program, _, _label = GM_PROGRAMS[track_name]
        track_summaries.append(
            {
                "track": track_name,
                "program": program,
                "is_drum": is_drum,
                "note_count": stats.cleaned_note_count,
                "raw_note_count": stats.raw_note_count,
                "removed_ghost_notes": stats.removed_ghost_notes,
                "snapped_key_notes": stats.snapped_key_notes,
                "download_url": (
                    f"/api/midi/{sha256}/download/{track_name}?options_hash={options_hash}"
                ),
            }
        )

    if on_progress:
        on_progress(96.0, "building_multitrack")

    multitrack_path = midi_dir / "all_multitrack.mid"
    write_multitrack_midi(cleaned_tracks, bpm=bpm, output_path=multitrack_path)

    primary_backend: MidiBackendType = (
        "dettato_mps"
        if "dettato_mps" in backends_used
        else "dettato_cpu"
        if "dettato_cpu" in backends_used
        else "onnx_coreml"
        if "onnx_coreml" in backends_used
        else "onnx_cpu"
        if "onnx_cpu" in backends_used
        else "dsp_fallback"
    )

    notes_json_path = midi_dir / "notes.json"
    write_notes_json(
        tracks_notes=cleaned_tracks,
        metadata_summary={
            "sha256": sha256,
            "options_hash": options_hash,
            "midi_engine": options.midi_engine,
            "separation_engine": options.separation_engine,
            "engine": options.separation_engine,
            "bpm": bpm,
            "key_tonic": key_tonic,
            "key_mode": key_mode,
            "key_label": key_label,
            "backend": primary_backend,
            "options": options.model_dump(),
        },
        output_path=notes_json_path,
    )
    cleanup_memory()

    return {
        "sha256": sha256,
        "options_hash": options_hash,
        "midi_engine": options.midi_engine,
        "separation_engine": options.separation_engine,
        "engine": options.separation_engine,
        "bpm": bpm,
        "key_tonic": key_tonic,
        "key_mode": key_mode,
        "key_label": key_label,
        "backend": primary_backend,
        "backend_detail": backend_details[0] if backend_details else "",
        "options": options.model_dump(),
        "guitar_split": guitar_split_stats,
        "tracks": track_summaries,
        "multitrack_download_url": (
            f"/api/midi/{sha256}/download/all-multitrack?options_hash={options_hash}"
        ),
        "daw_pack_download_url": (
            f"/api/midi/{sha256}/export-daw-pack?engine={options.separation_engine}&options_hash={options_hash}"
        ),
        "notes_json_path": str(notes_json_path),
    }
