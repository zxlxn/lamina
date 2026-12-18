from __future__ import annotations

import json
import os
import wave
import zipfile
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.schemas import MidiCleanOptions, STEM_NAMES
from app.services.audio_metadata import probe_audio_metadata
from app.services.cache import CacheManager, compute_sha256_file
from app.services.midi import compute_midi_options_hash
from app.services.midi.exporter import write_multitrack_midi, write_notes_json, write_single_track_midi
from app.services.midi.types import NoteEvent


def _write_stereo_wav(path: Path, freq: float = 220.0, sr: int = 44100, dur: float = 0.6) -> None:
    t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
    wave_mono = (0.3 * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)
    stereo = np.stack([wave_mono, wave_mono], axis=0)
    interleaved = np.clip(stereo.T.reshape(-1), -1.0, 1.0)
    pcm = (interleaved * 32767.0).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _seed_full_track(cache: CacheManager, uploads_dir: Path) -> tuple[str, str]:
    src_wav = uploads_dir / "bundle_song.wav"
    _write_stereo_wav(src_wav, freq=220.0)
    sha256 = compute_sha256_file(src_wav)
    meta = probe_audio_metadata(src_wav)
    cache.save_upload(sha256, src_wav, ".wav", "bundle_song.wav", meta)

    cache.save_source_meta(
        sha256,
        {"title": "Aurora Riff", "artist": "Lamina Trio", "album": "Demos"},
    )
    cache.save_enrichment(
        sha256,
        {
            "sha256": sha256,
            "title": "Aurora Riff",
            "artist": "Lamina Trio",
            "album": "Demos",
            "cover_url": f"/api/catalog/cover/{sha256}",
            "lyrics_status": "synced",
            "synced_lines": [{"time_sec": 0.1, "text": "Shining dawn"}],
            "plain_lyrics": "Shining dawn",
            "source": "lrclib",
        },
    )
    cover_path = cache.get_cover_path(sha256)
    cover_path.parent.mkdir(parents=True, exist_ok=True)
    cover_path.write_bytes(b"\xff\xd8\xff\xe0FAKEJPEGDATA0123456789")

    stems_dir = cache.get_stems_dir(sha256, "htdemucs_6s")
    for stem in STEM_NAMES:
        _write_stereo_wav(stems_dir / f"{stem}.wav", freq=220.0 if stem == "guitar" else 110.0)
    _write_stereo_wav(stems_dir / "guitar_left.wav", freq=220.0)
    _write_stereo_wav(stems_dir / "guitar_right.wav", freq=330.0)

    cache.save_job_result(
        sha256,
        "separate_stems__htdemucs_6s",
        {
            "sha256": sha256,
            "engine": "htdemucs_6s",
            "bpm": 124.0,
            "key_tonic": "A",
            "key_mode": "minor",
            "key_label": "A minor",
            "key_confidence": 0.91,
            "beat_times": [0.1, 0.5839, 1.0677],
            "downbeat_offset": 0.1,
            "tuning_cents": -5.0,
            "stems": {
                s: f"/api/audio/{sha256}/stems/{s}?engine=htdemucs_6s" for s in STEM_NAMES
            },
            "peaks": {s: [0.2] * 240 for s in STEM_NAMES},
            "guitar_stems": {
                "guitar_1": f"/api/audio/{sha256}/stems/guitar_1?engine=htdemucs_6s",
                "guitar_2": f"/api/audio/{sha256}/stems/guitar_2?engine=htdemucs_6s",
            },
            "guitar_peaks": {
                "guitar_1": [0.3] * 240,
                "guitar_2": [0.25] * 240,
            },
        },
    )

    opts = MidiCleanOptions(quantize="1/8")
    opts_hash = compute_midi_options_hash(opts)
    midi_dir = cache.get_midi_dir(sha256, opts_hash)
    midi_dir.mkdir(parents=True, exist_ok=True)
    # Include D2 Drop D note so manifest captures drop_d guitar tuning
    guitar_notes = [
        NoteEvent(pitch=38, start=0.1, end=0.5, velocity=100),
        NoteEvent(pitch=45, start=0.1, end=0.5, velocity=100),
    ]
    tracks_notes = {"guitar_lead": guitar_notes, "drums": []}
    write_notes_json(
        tracks_notes=tracks_notes,  # type: ignore[arg-type]
        metadata_summary={
            "sha256": sha256,
            "bpm": 124.0,
            "key_tonic": "A",
            "key_mode": "minor",
            "key_label": "A minor",
            "options": opts.model_dump(),
        },
        output_path=cache.get_midi_notes_json_path(sha256, opts_hash),
    )
    write_single_track_midi(
        guitar_notes, "guitar_lead", 124.0, cache.get_midi_track_path(sha256, opts_hash, "guitar_lead")
    )
    write_multitrack_midi(
        tracks_notes, 124.0, cache.get_midi_multitrack_path(sha256, opts_hash)  # type: ignore[arg-type]
    )
    cache.save_job_result(
        sha256,
        f"transcribe_midi__{opts_hash}",
        {
            "sha256": sha256,
            "separation_engine": "htdemucs_6s",
            "midi_engine": "dettato",
            "options_hash": opts_hash,
            "options": opts.model_dump(),
            "bpm": 124.0,
            "key_tonic": "A",
            "key_mode": "minor",
            "key_label": "A minor",
            "multitrack_download_url": f"/api/midi/{sha256}/download/all-multitrack?options_hash={opts_hash}",
            "daw_pack_download_url": f"/api/midi/{sha256}/export-daw-pack?engine=htdemucs_6s&options_hash={opts_hash}",
            "tracks": [
                {
                    "track": "guitar_lead",
                    "program": 29,
                    "is_drum": False,
                    "note_count": 2,
                    "raw_note_count": 2,
                    "removed_ghost_notes": 0,
                    "snapped_key_notes": 0,
                    "backend": "dettato_cpu",
                    "backend_detail": "test",
                    "download_url": f"/api/midi/{sha256}/download/guitar_lead?options_hash={opts_hash}",
                }
            ],
        },
    )
    cache.save_latest_midi_hash(sha256, opts_hash)
    return sha256, opts_hash


def test_lamina_bundle_export_and_import_roundtrip(tmp_path: Path) -> None:
    src_settings = Settings(tmp_dir=tmp_path / "src_tmp")
    src_settings.ensure_dirs()
    dst_settings = Settings(tmp_dir=tmp_path / "dst_tmp")
    dst_settings.ensure_dirs()

    src_app = create_app(src_settings)
    with TestClient(src_app) as src_client:
        sha256, opts_hash = _seed_full_track(src_app.state.cache, src_settings.uploads_dir)

        export_compact = src_client.get(f"/api/library/{sha256}/export-bundle?quality=compact")
        assert export_compact.status_code == 200
        assert ".lamina" in export_compact.headers["content-disposition"]
        compact_bytes = export_compact.content

        compact_path = tmp_path / "aurora_compact.lamina"
        compact_path.write_bytes(compact_bytes)
        with zipfile.ZipFile(compact_path, "r") as zf:
            names = set(zf.namelist())
            assert "manifest.json" in names
            assert "cover.jpg" in names
            assert "stems/vocals.ogg" in names
            assert "stems/guitar_left.ogg" in names
            assert "stems/guitar_right.ogg" in names
            assert "midi/notes.json" in names
            assert "midi/all_multitrack.mid" in names
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            assert manifest["format_version"] == 1
            assert manifest["guitar_tuning"] == "drop_d"
            assert manifest["analysis"]["key_label"] == "A minor"
            assert manifest["analysis"]["bpm"] == 124.0

        export_high = src_client.get(f"/api/library/{sha256}/export-bundle?quality=high")
        assert export_high.status_code == 200
        high_path = tmp_path / "aurora_high.lamina"
        high_path.write_bytes(export_high.content)
        with zipfile.ZipFile(high_path, "r") as zf:
            assert "stems/vocals.mp3" in zf.namelist()

    # Import into completely empty library & verify zero AI execution required
    dst_app = create_app(dst_settings)
    with TestClient(dst_app) as dst_client:
        resp = dst_client.post(
            "/api/library/import-bundle",
            files={"file": ("Aurora Riff.lamina", compact_bytes, "application/octet-stream")},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["sha256"] == sha256
        assert body["title"] == "Aurora Riff"
        assert body["artist"] == "Lamina Trio"
        assert body["has_stems"] is True
        assert body["has_midi"] is True
        assert body["already_existed"] is False

        opened = body["open_result"]
        assert opened["separation"]["bpm"] == 124.0
        assert opened["separation"]["key_label"] == "A minor"
        assert opened["separation"]["beat_times"] == [0.1, 0.5839, 1.0677]
        assert "guitar_1" in opened["separation"]["guitar_stems"]
        assert opened["midi_result"]["options_hash"] == opts_hash
        assert opened["enrichment"]["synced_lines"][0]["text"] == "Shining dawn"

        # Immediately listed & playable in new library with zero queued/running jobs
        lib_resp = dst_client.get("/api/library")
        assert lib_resp.status_code == 200
        items = lib_resp.json()["tracks"]
        assert len(items) == 1
        assert items[0]["has_stems"] is True
        assert items[0]["has_midi"] is True
        assert items[0]["active_job_status"] is None


def test_lamina_bundle_import_blocks_zip_slip_and_bad_archive(tmp_path: Path) -> None:
    settings = Settings(tmp_dir=tmp_path / "sec_tmp")
    settings.ensure_dirs()
    app = create_app(settings)

    evil_zip = tmp_path / "evil.lamina"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"format_version": 1, "sha256": "a" * 64}))
        zf.writestr("../escape.txt", "pwned")

    with TestClient(app) as client:
        resp = client.post(
            "/api/library/import-bundle",
            files={"file": ("evil.lamina", evil_zip.read_bytes(), "application/octet-stream")},
        )
        assert resp.status_code == 400
        assert "traversal" in resp.json()["detail"].lower()

        bad_ext = client.post(
            "/api/library/import-bundle",
            files={"file": ("evil.zip", evil_zip.read_bytes(), "application/zip")},
        )
        assert bad_ext.status_code == 400


def test_system_hardware_settings_and_cache_clear(tmp_path: Path) -> None:
    settings = Settings(tmp_dir=tmp_path / "sys_tmp")
    settings.ensure_dirs()
    app = create_app(settings)

    with TestClient(app) as client:
        hw_resp = client.get("/api/system/hardware")
        assert hw_resp.status_code == 200
        hw = hw_resp.json()
        assert hw["device"] in ("cuda", "mps", "cpu")
        assert hw["cpu_cores"] >= 1
        assert hw["cpu_threads"] >= 1
        assert hw["cpu_thread_preset"] == "auto_75"
        assert hw["app_version"] == "1.2.1"

        patch_resp = client.patch("/api/system/settings", json={"cpu_thread_preset": "quiet_50"})
        assert patch_resp.status_code == 200
        patched = patch_resp.json()
        assert patched["cpu_thread_preset"] == "quiet_50"
        expected_quiet = max(1, int((os.cpu_count() or 1) * 0.50))
        assert patched["cpu_threads"] == expected_quiet

        # Seed a temp upload & export artifact, then verify cache clear frees them safely
        sha, _ = _seed_full_track(app.state.cache, settings.uploads_dir)
        temp_upload = settings.uploads_dir / "leftover.wav"
        temp_upload.write_bytes(b"0" * 4096)
        export_file = settings.cache_dir / sha / "exports" / "htdemucs_6s" / "vocals.mp3"
        export_file.parent.mkdir(parents=True, exist_ok=True)
        export_file.write_bytes(b"1" * 4096)

        clr_resp = client.post(
            "/api/system/cache/clear",
            json={"pinned_sha256s": [sha], "clear_tracks": False},
        )
        assert clr_resp.status_code == 200
        clr = clr_resp.json()
        assert clr["freed_bytes"] >= 8192
        assert not temp_upload.exists()
        assert not export_file.exists()
        # Library track remains intact
        assert app.state.cache.has_upload(sha)
