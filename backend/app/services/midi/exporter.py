from __future__ import annotations

import os
import uuid
import zipfile
from pathlib import Path
from typing import Any

import pretty_midi

from app.schemas import MidiTrackName, STEM_NAMES, StemName
from app.services.cache import write_json_atomic
from app.services.midi.types import NoteEvent

GM_PROGRAMS: dict[MidiTrackName, tuple[int, bool, str]] = {
    "vocals": (52, False, "Vocals"),
    "guitar_lead": (29, False, "Guitar 1 (Lead)"),
    "guitar_rhythm": (27, False, "Guitar 2 (Rhythm)"),
    "guitar": (27, False, "Guitar"),
    "bass": (33, False, "Bass"),
    "piano": (0, False, "Piano"),
    "other": (48, False, "Other"),
    "drums": (0, True, "Drums"),
}

CANONICAL_TRACK_ORDER: tuple[MidiTrackName, ...] = (
    "vocals",
    "guitar_lead",
    "guitar_rhythm",
    "guitar",
    "bass",
    "piano",
    "other",
    "drums",
)


def _write_midi_atomic(pm: pretty_midi.PrettyMIDI, target_path: Path) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.with_name(f".{target_path.stem}.{uuid.uuid4().hex}.tmp.mid")
    pm.write(str(tmp_path))
    os.replace(tmp_path, target_path)


def _build_instrument(track: MidiTrackName, notes: list[NoteEvent]) -> pretty_midi.Instrument:
    program, is_drum, label = GM_PROGRAMS[track]
    inst = pretty_midi.Instrument(program=program, is_drum=is_drum, name=label)
    for note in notes:
        inst.notes.append(
            pretty_midi.Note(
                velocity=max(1, min(127, int(note.velocity))),
                pitch=max(0, min(127, int(note.pitch))),
                start=max(0.0, float(note.start)),
                end=max(float(note.start) + 0.02, float(note.end)),
            )
        )
    return inst


def write_single_track_midi(
    notes: list[NoteEvent],
    track_name: MidiTrackName,
    bpm: float,
    output_path: Path,
) -> Path:
    effective_bpm = bpm if bpm > 0.0 else 120.0
    pm = pretty_midi.PrettyMIDI(initial_tempo=effective_bpm)
    pm.instruments.append(_build_instrument(track_name, notes))
    _write_midi_atomic(pm, output_path)
    return output_path


def write_multitrack_midi(
    tracks_notes: dict[MidiTrackName, list[NoteEvent]],
    bpm: float,
    output_path: Path,
) -> Path:
    effective_bpm = bpm if bpm > 0.0 else 120.0
    pm = pretty_midi.PrettyMIDI(initial_tempo=effective_bpm)
    for track_name in CANONICAL_TRACK_ORDER:
        if track_name in tracks_notes:
            pm.instruments.append(_build_instrument(track_name, tracks_notes[track_name]))
    _write_midi_atomic(pm, output_path)
    return output_path


def write_notes_json(
    tracks_notes: dict[MidiTrackName, list[NoteEvent]],
    metadata_summary: dict[str, Any],
    output_path: Path,
) -> Path:
    """Persist structured per-track note events for M4 piano roll & alphaTab views."""
    payload = {
        **metadata_summary,
        "tracks": {
            track: [n.to_dict() for n in notes]
            for track, notes in tracks_notes.items()
        },
    }
    write_json_atomic(output_path, payload)
    return output_path


def build_daw_zip_pack(
    stem_paths: dict[StemName, Path],
    multitrack_midi_path: Path,
    individual_midi_paths: dict[MidiTrackName, Path],
    base_name: str,
    bpm: float,
    key_label: str,
    exports_dir: Path,
) -> Path:
    """Bundle 6 stem WAVs + aligned multitrack & per-track MIDIs into a one-click ZIP."""
    exports_dir.mkdir(parents=True, exist_ok=True)
    zip_path = exports_dir / f"daw_pack_{uuid.uuid4().hex}.zip"
    tmp_zip = zip_path.with_name(f".{zip_path.name}.tmp")

    safe_base = base_name.strip() or "lamina_track"
    readme = (
        f"Lamina DAW Pack\n"
        f"Track: {safe_base}\n"
        f"Tempo: {bpm:.1f} BPM\n"
        f"Key: {key_label}\n\n"
        f"Contents:\n"
        f"- stems/01_vocals.wav .. 06_other.wav (44.1kHz Stereo WAV)\n"
        f"- midi/{safe_base}_all_multitrack.mid (GM Multitrack MIDI aligned to {bpm:.1f} BPM)\n"
        f"- midi/tracks/*.mid (Individual instrument MIDI files)\n"
    )

    try:
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for idx, stem in enumerate(STEM_NAMES, start=1):
                stem_file = stem_paths[stem]
                zf.write(stem_file, arcname=f"stems/0{idx}_{stem}.wav")

            zf.write(
                multitrack_midi_path,
                arcname=f"midi/{safe_base}_all_multitrack.mid",
            )
            for track_name, midi_file in individual_midi_paths.items():
                if midi_file.exists():
                    zf.write(
                        midi_file,
                        arcname=f"midi/tracks/{safe_base}_{track_name}.mid",
                    )
            zf.writestr("README_DAW.txt", readme)

        os.replace(tmp_zip, zip_path)
        return zip_path
    finally:
        if tmp_zip.exists():
            tmp_zip.unlink()
