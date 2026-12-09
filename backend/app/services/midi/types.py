from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class NoteEvent:
    pitch: int
    start: float
    end: float
    velocity: int
    pan_score: float = 0.0

    def to_dict(self) -> dict[str, float | int]:
        return {
            "pitch": int(self.pitch),
            "start": round(float(self.start), 4),
            "end": round(float(self.end), 4),
            "velocity": int(self.velocity),
            "pan_score": round(float(self.pan_score), 4),
        }


@dataclass(slots=True)
class CleaningStats:
    raw_note_count: int
    cleaned_note_count: int
    removed_ghost_notes: int
    snapped_key_notes: int
    quantized_notes: int
