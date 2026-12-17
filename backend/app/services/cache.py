from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

from app.schemas import (
    AudioExportFormat,
    AudioMetadata,
    AudioTrackName,
    MidiTrackName,
    STEM_NAMES,
    UploadResponse,
)


def compute_sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def write_json_atomic(target: Path, payload: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    tmp_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(tmp_path, target)


class CacheManager:
    """Content-addressed SHA-256 cache for uploads, job outputs, stems, and MIDI."""

    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _entry_dir(self, sha256: str) -> Path:
        return self.cache_dir / sha256

    def _upload_meta_path(self, sha256: str) -> Path:
        return self._entry_dir(sha256) / "upload.json"

    def _jobs_cache_dir(self, sha256: str) -> Path:
        return self._entry_dir(sha256) / "jobs"

    def get_stems_dir(self, sha256: str, engine: str) -> Path:
        return self._entry_dir(sha256) / "stems" / engine

    def get_stem_path(
        self, sha256: str, engine: str, track: AudioTrackName
    ) -> Path | None:
        stems_dir = self.get_stems_dir(sha256, engine)
        if track == "guitar_1":
            candidate = stems_dir / "guitar_left.wav"
        elif track == "guitar_2":
            candidate = stems_dir / "guitar_right.wav"
        else:
            candidate = stems_dir / f"{track}.wav"
        return candidate if candidate.exists() else None

    def get_guitar_split_paths(
        self, sha256: str, engine: str
    ) -> dict[str, Path] | None:
        stems_dir = self.get_stems_dir(sha256, engine)
        left_p = stems_dir / "guitar_left.wav"
        right_p = stems_dir / "guitar_right.wav"
        if left_p.exists() and right_p.exists():
            return {"guitar_1": left_p, "guitar_2": right_p}
        return None

    def get_all_stem_paths(
        self, sha256: str, engine: str
    ) -> dict[StemName, Path] | None:
        stems_dir = self.get_stems_dir(sha256, engine)
        paths: dict[StemName, Path] = {}
        for stem in STEM_NAMES:
            candidate = stems_dir / f"{stem}.wav"
            if not candidate.exists():
                return None
            paths[stem] = candidate
        return paths

    def get_stem_export_path(
        self,
        sha256: str,
        engine: str,
        track: AudioTrackName,
        fmt: AudioExportFormat,
    ) -> Path:
        return self._entry_dir(sha256) / "exports" / engine / f"{track}.{fmt}"

    def get_midi_dir(self, sha256: str, options_hash: str) -> Path:
        return self._entry_dir(sha256) / "midi" / options_hash

    def get_midi_track_path(
        self, sha256: str, options_hash: str, track: MidiTrackName
    ) -> Path:
        return self.get_midi_dir(sha256, options_hash) / f"{track}.mid"

    def get_midi_multitrack_path(self, sha256: str, options_hash: str) -> Path:
        return self.get_midi_dir(sha256, options_hash) / "all_multitrack.mid"

    def get_midi_notes_json_path(self, sha256: str, options_hash: str) -> Path:
        return self.get_midi_dir(sha256, options_hash) / "notes.json"

    def save_latest_midi_hash(self, sha256: str, options_hash: str) -> None:
        write_json_atomic(
            self._entry_dir(sha256) / "midi" / "latest.json",
            {"options_hash": options_hash, "updated_at": time.time()},
        )

    def get_latest_midi_hash(self, sha256: str) -> str | None:
        latest_path = self._entry_dir(sha256) / "midi" / "latest.json"
        if not latest_path.exists():
            return None
        data = json.loads(latest_path.read_text(encoding="utf-8"))
        return data.get("options_hash")

    def has_upload(self, sha256: str) -> bool:
        return (
            self._upload_meta_path(sha256).exists()
            and self.get_audio_path(sha256) is not None
        )

    def get_audio_path(self, sha256: str) -> Path | None:
        meta_path = self._upload_meta_path(sha256)
        if not meta_path.exists():
            return None
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        ext = data.get("extension", "")
        candidate = self._entry_dir(sha256) / f"source{ext}"
        return candidate if candidate.exists() else None

    def get_upload(self, sha256: str) -> UploadResponse | None:
        meta_path = self._upload_meta_path(sha256)
        if not meta_path.exists():
            return None
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        return UploadResponse(
            sha256=data["sha256"],
            filename=data["filename"],
            extension=data["extension"],
            cached=True,
            metadata=AudioMetadata.model_validate(data["metadata"]),
        )

    def save_upload(
        self,
        sha256: str,
        temp_file: Path,
        extension: str,
        filename: str,
        metadata: AudioMetadata,
    ) -> UploadResponse:
        entry_dir = self._entry_dir(sha256)
        entry_dir.mkdir(parents=True, exist_ok=True)
        ext = extension.lower()
        target_audio = entry_dir / f"source{ext}"

        if not target_audio.exists():
            tmp_audio = entry_dir / f".source.{uuid.uuid4().hex}{ext}.tmp"
            shutil.move(str(temp_file), str(tmp_audio))
            os.replace(tmp_audio, target_audio)
        elif temp_file.exists():
            temp_file.unlink()

        record_payload = {
            "sha256": sha256,
            "filename": filename,
            "extension": ext,
            "stored_audio": target_audio.name,
            "created_at": time.time(),
            "metadata": metadata.model_dump(),
        }
        write_json_atomic(self._upload_meta_path(sha256), record_payload)

        return UploadResponse(
            sha256=sha256,
            filename=filename,
            extension=ext,
            cached=False,
            metadata=metadata,
        )

    def get_job_result(self, sha256: str, cache_key: str) -> dict[str, Any] | None:
        result_path = self._jobs_cache_dir(sha256) / f"{cache_key}.json"
        if not result_path.exists():
            return None
        data = json.loads(result_path.read_text(encoding="utf-8"))
        return data.get("result")

    def save_job_result(
        self,
        sha256: str,
        cache_key: str,
        result: dict[str, Any],
    ) -> None:
        result_path = self._jobs_cache_dir(sha256) / f"{cache_key}.json"
        write_json_atomic(
            result_path,
            {
                "sha256": sha256,
                "cache_key": cache_key,
                "updated_at": time.time(),
                "result": result,
            },
        )

    def get_source_meta_path(self, sha256: str) -> Path:
        return self._entry_dir(sha256) / "source_meta.json"

    def save_source_meta(self, sha256: str, meta: dict[str, Any]) -> None:
        write_json_atomic(self.get_source_meta_path(sha256), meta)

    def get_source_meta(self, sha256: str) -> dict[str, Any] | None:
        path = self.get_source_meta_path(sha256)
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def get_enrichment_path(self, sha256: str) -> Path:
        return self._entry_dir(sha256) / "enrichment.json"

    def save_enrichment(self, sha256: str, payload: dict[str, Any]) -> None:
        write_json_atomic(self.get_enrichment_path(sha256), payload)

    def get_enrichment(self, sha256: str) -> dict[str, Any] | None:
        path = self.get_enrichment_path(sha256)
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def get_cover_path(self, sha256: str) -> Path:
        return self._entry_dir(sha256) / "cover.jpg"
