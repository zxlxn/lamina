from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Literal

from app.schemas import (
    MidiBackendType,
    MidiCleanOptions,
    MidiTrackName,
    StemName,
)
from app.services.midi.cleaner import clean_notes
from app.services.midi.drum_transcriber import transcribe_drums
from app.services.midi.exporter import (
    GM_PROGRAMS,
    write_multitrack_midi,
    write_notes_json,
    write_single_track_midi,
)
from app.services.midi.multi_guitar_split import split_guitar_notes
from app.services.midi.pitched_transcriber import transcribe_pitched
from app.services.midi.types import NoteEvent
from app.services.separation.base import cleanup_memory

ProgressCallback = Callable[[float, str], None]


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
) -> dict[str, Any]:
    """Transcribe all 6 stems to cleaned GM MIDI, split guitar, and save M4 notes.json."""
    options_hash = compute_midi_options_hash(options)
    midi_dir.mkdir(parents=True, exist_ok=True)

    raw_tracks: dict[MidiTrackName, list[NoteEvent]] = {}
    backends_used: list[MidiBackendType] = []
    backend_details: list[str] = []
    guitar_split_stats: dict[str, Any] = {}

    pitched_steps: list[tuple[StemName, float, str]] = [
        ("vocals", 18.0, "transcribing_vocals"),
        ("guitar", 32.0, "transcribing_guitar"),
        ("bass", 48.0, "transcribing_bass"),
        ("piano", 60.0, "transcribing_piano"),
        ("other", 72.0, "transcribing_other"),
    ]

    for stem, pct, stage in pitched_steps:
        if on_progress:
            on_progress(pct, stage)
        notes, backend, detail = transcribe_pitched(
            audio_path=stem_paths[stem],
            stem_name=stem,
            onnx_model_path=onnx_model_path,
            ffmpeg_bin=ffmpeg_bin,
        )
        backends_used.append(backend)
        backend_details.append(f"{stem}: {detail}")

        if stem == "guitar" and options.multi_guitar_split:
            if on_progress:
                on_progress(40.0, "splitting_multi_guitar")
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
        cleaned, stats = clean_notes(
            notes=raw_notes,
            bpm=bpm,
            key_tonic=key_tonic,
            key_mode=key_mode,
            ghost_note_cut=options.ghost_note_cut,
            ghost_note_min_ms=options.ghost_note_min_ms,
            quantize=options.quantize,
            key_snap=options.key_snap,
            is_drum=is_drum,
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
        "onnx_coreml"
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
            "engine": options.engine,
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
        "engine": options.engine,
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
            f"/api/midi/{sha256}/export-daw-pack?engine={options.engine}&options_hash={options_hash}"
        ),
        "notes_json_path": str(notes_json_path),
    }
