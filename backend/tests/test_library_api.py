from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from fastapi.testclient import TestClient

from app.schemas import JobRecord, MidiCleanOptions, STEM_NAMES
from app.services.audio_metadata import probe_audio_metadata
from app.services.cache import CacheManager, compute_sha256_file
from app.services.midi import compute_midi_options_hash
from app.services.midi.exporter import write_multitrack_midi, write_notes_json
from app.services.midi.types import NoteEvent


def _seed_complete_library_track(
    client: TestClient,
    sample_wav_path: Path,
    *,
    filename: str = "Studio Track.wav",
    title: str = "Studio Track",
    artist: str = "Lamina Artist",
    bpm: float = 118.0,
    key_label: str = "A minor",
    with_midi: bool = True,
) -> tuple[str, str]:
    cache: CacheManager = client.app.state.cache
    temp_copy = client.app.state.settings.uploads_dir / f"{uuid.uuid4().hex}_{filename}"
    temp_copy.write_bytes(sample_wav_path.read_bytes())
    sha256 = compute_sha256_file(temp_copy)
    meta = probe_audio_metadata(temp_copy)
    cache.save_upload(sha256, temp_copy, ".wav", filename, meta)

    cache.save_source_meta(
        sha256,
        {
            "title": title,
            "artist": artist,
            "album": "Test LP",
            "thumbnail_url": "https://example.com/source_thumb.jpg",
            "duration_seconds": meta.duration_seconds,
        },
    )

    stems_dir = cache.get_stems_dir(sha256, "htdemucs_6s")
    stems_dir.mkdir(parents=True, exist_ok=True)
    stem_urls: dict[str, str] = {}
    peaks: dict[str, list[float]] = {}
    for stem in STEM_NAMES:
        stem_path = stems_dir / f"{stem}.wav"
        stem_path.write_bytes(sample_wav_path.read_bytes())
        stem_urls[stem] = f"/api/audio/{sha256}/stems/{stem}?engine=htdemucs_6s"
        peaks[stem] = [0.25] * 24

    cache.save_job_result(
        sha256,
        "separate_stems__htdemucs_6s",
        {
            "sha256": sha256,
            "engine": "htdemucs_6s",
            "worker_pid": 1234,
            "bpm": bpm,
            "key_tonic": "A",
            "key_mode": "minor",
            "key_label": key_label,
            "key_confidence": 0.9,
            "stems": stem_urls,
            "peaks": peaks,
        },
    )

    cache.save_enrichment(
        sha256,
        {
            "sha256": sha256,
            "title": title,
            "artist": artist,
            "album": "Test LP",
            "cover_url": "https://example.com/enrichment_cover.jpg",
            "lyrics_status": "synced",
            "synced_lines": [{"time_sec": 1.0, "text": "Hello Lamina"}],
            "plain_lyrics": "Hello Lamina",
            "source": "lrclib",
        },
    )

    options_hash = ""
    if with_midi:
        opts = MidiCleanOptions(midi_engine="dettato", separation_engine="htdemucs_6s")
        options_hash = compute_midi_options_hash(opts)
        midi_dir = cache.get_midi_dir(sha256, options_hash)
        midi_dir.mkdir(parents=True, exist_ok=True)
        tracks_notes = {
            "guitar_lead": [NoteEvent(pitch=64, start=0.2, end=0.8, velocity=95)],
            "bass": [NoteEvent(pitch=40, start=0.2, end=0.9, velocity=90)],
        }
        write_multitrack_midi(tracks_notes, bpm=bpm, output_path=midi_dir / "all_multitrack.mid")
        notes_json_path = midi_dir / "notes.json"
        write_notes_json(
            tracks_notes=tracks_notes,
            metadata_summary={
                "sha256": sha256,
                "options_hash": options_hash,
                "bpm": bpm,
                "key_label": key_label,
            },
            output_path=notes_json_path,
        )
        midi_result = {
            "sha256": sha256,
            "options_hash": options_hash,
            "midi_engine": "dettato",
            "separation_engine": "htdemucs_6s",
            "engine": "htdemucs_6s",
            "bpm": bpm,
            "key_tonic": "A",
            "key_mode": "minor",
            "key_label": key_label,
            "backend": "dettato_mps",
            "backend_detail": "Dettato HD",
            "options": opts.model_dump(),
            "tracks": [
                {
                    "track": "guitar_lead",
                    "program": 29,
                    "is_drum": False,
                    "note_count": 1,
                    "raw_note_count": 1,
                    "removed_ghost_notes": 0,
                    "snapped_key_notes": 0,
                    "download_url": f"/api/midi/{sha256}/download/guitar_lead?options_hash={options_hash}",
                }
            ],
            "multitrack_download_url": f"/api/midi/{sha256}/download/all-multitrack?options_hash={options_hash}",
            "daw_pack_download_url": f"/api/midi/{sha256}/export-daw-pack?engine=htdemucs_6s&options_hash={options_hash}",
            "notes_json_path": str(notes_json_path),
        }
        cache.save_job_result(sha256, f"transcribe_midi__{options_hash}", midi_result)
        cache.save_latest_midi_hash(sha256, options_hash)

    return sha256, options_hash


def test_library_list_open_and_restore_midi_job_when_jobs_wiped(
    client: TestClient,
    sample_wav_path: Path,
) -> None:
    empty_resp = client.get("/api/library")
    assert empty_resp.status_code == 200
    assert empty_resp.json() == {"tracks": []}

    sha256, _options_hash = _seed_complete_library_track(client, sample_wav_path)

    # Clear all job files to simulate fresh server startup
    for job_file in client.app.state.settings.jobs_dir.glob("*.json"):
        job_file.unlink()
    client.app.state.job_manager._jobs.clear()

    list_resp = client.get("/api/library")
    assert list_resp.status_code == 200
    tracks = list_resp.json()["tracks"]
    assert len(tracks) == 1
    item = tracks[0]
    assert item["sha256"] == sha256
    assert item["title"] == "Studio Track"
    assert item["artist"] == "Lamina Artist"
    assert item["artwork_url"] == "https://example.com/enrichment_cover.jpg"
    assert item["bpm"] == 118.0
    assert item["key_label"] == "A minor"
    assert item["has_stems"] is True
    assert item["has_midi"] is True
    assert item["midi_engine"] == "dettato"

    # Open track in 0.5s without re-separating or re-transcribing
    open_resp = client.post(f"/api/library/{sha256}/open")
    assert open_resp.status_code == 200
    opened = open_resp.json()
    assert opened["upload"]["sha256"] == sha256
    assert opened["separation"]["bpm"] == 118.0
    assert opened["midi_result"]["midi_engine"] == "dettato"
    assert opened["enrichment"]["synced_lines"][0]["text"] == "Hello Lamina"

    midi_job_id = opened["midi_job_id"]
    assert isinstance(midi_job_id, str) and len(midi_job_id) > 0

    # Restored midi_job_id must work seamlessly with notes & alphatex endpoints
    notes_resp = client.get(f"/api/midi/{midi_job_id}/notes")
    assert notes_resp.status_code == 200
    assert len(notes_resp.json()["tracks"]["guitar_lead"]) == 1

    tex_resp = client.get(f"/api/midi/{midi_job_id}/alphatex", params={"track": "guitar_lead"})
    assert tex_resp.status_code == 200
    assert "note_count" in tex_resp.json()


def test_library_delete_and_guards(
    client: TestClient,
    sample_wav_path: Path,
) -> None:
    sha256, _ = _seed_complete_library_track(client, sample_wav_path, with_midi=False)

    # Validation errors
    assert client.post("/api/library/not_a_sha/open").status_code == 400
    assert client.post(f"/api/library/{'0' * 64}/open").status_code == 404
    assert client.delete("/api/library/bad").status_code == 400

    # Active running job prevents deletion with 409 Conflict
    active_job = JobRecord(
        job_id="active1",
        sha256=sha256,
        job_type="separate_stems",
        status="running",
        progress=50.0,
        stage="separating_stems",
        cached=False,
        created_at=time.time(),
        updated_at=time.time(),
    )
    client.app.state.job_manager._save_job(active_job)
    conflict = client.delete(f"/api/library/{sha256}")
    assert conflict.status_code == 409

    # Mark job completed so delete succeeds and cleans both cache and job record
    client.app.state.job_manager._update_job("active1", status="succeeded", progress=100.0)
    del_resp = client.delete(f"/api/library/{sha256}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] is True
    assert del_resp.json()["removed_jobs"] >= 1
    assert not (client.app.state.settings.cache_dir / sha256).exists()
    assert client.get("/api/library").json()["tracks"] == []


def test_library_includes_live_job_status_and_job_control_endpoints(
    client: TestClient,
    sample_wav_path: Path,
) -> None:
    import wave

    wav2 = client.app.state.settings.uploads_dir / "track2_distinct.wav"
    with wave.open(str(wav2), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(44100)
        wf.writeframes(b"\x00" * (44250 * 2 * 2))

    sha1, _ = _seed_complete_library_track(
        client, sample_wav_path, filename="Track One.wav", title="Track One", with_midi=False
    )
    sha2, _ = _seed_complete_library_track(
        client, wav2, filename="Track Two.wav", title="Track Two", with_midi=False
    )

    manager = client.app.state.job_manager
    now = time.time()

    running_job = JobRecord(
        job_id="run_job_1",
        sha256=sha1,
        job_type="transcribe_midi",
        status="running",
        progress=45.0,
        stage="transcribing_guitar",
        cached=False,
        created_at=now - 5.0,
        updated_at=now,
        started_at=now - 5.0,
        eta_seconds=22.0,
    )
    queued_job = JobRecord(
        job_id="queue_job_2",
        sha256=sha2,
        job_type="separate_stems",
        status="queued",
        progress=0.0,
        stage="queued",
        cached=False,
        created_at=now,
        updated_at=now,
        eta_seconds=40.0,
    )
    manager._save_job(running_job)
    manager._eta_states["run_job_1"] = {
        "initial_eta": 22.0,
        "infer_start_ts": now - 5.0,
        "last_eta_sec": 22.0,
        "last_eta_ts": now,
        "calibrated": True,
    }
    manager._save_job(queued_job)
    manager._pending_queue.append("queue_job_2")
    manager._pending_specs["queue_job_2"] = {
        "sha256": sha2,
        "job_type": "separate_stems",
        "audio_path": str(client.app.state.cache.get_audio_path(sha2)),
        "cache_key": "separate_stems__htdemucs_6s",
        "options": {"engine": "htdemucs_6s"},
    }

    list_resp = client.get("/api/library")
    assert list_resp.status_code == 200
    by_sha = {item["sha256"]: item for item in list_resp.json()["tracks"]}

    assert by_sha[sha1]["active_job_id"] == "run_job_1"
    assert by_sha[sha1]["active_job_type"] == "transcribe_midi"
    assert by_sha[sha1]["active_job_status"] == "running"
    assert by_sha[sha1]["active_job_progress"] == 45.0
    assert 20.0 <= by_sha[sha1]["active_job_eta_seconds"] <= 23.0
    assert by_sha[sha1]["queue_position"] is None

    assert by_sha[sha2]["active_job_id"] == "queue_job_2"
    assert by_sha[sha2]["active_job_type"] == "separate_stems"
    assert by_sha[sha2]["active_job_status"] == "queued"
    assert by_sha[sha2]["queue_position"] == 1

    # Open track re-attaches active jobs cleanly
    open2 = client.post(f"/api/library/{sha2}/open")
    assert open2.status_code == 200
    assert open2.json()["active_separation_job"]["job_id"] == "queue_job_2"

    # 404 for unknown jobs
    assert client.post("/api/jobs/does_not_exist/cancel").status_code == 404
    assert client.post("/api/jobs/does_not_exist/prioritize").status_code == 404

    # Cancel queued job via HTTP API, then verify second cancel yields 409 Conflict
    cancel_resp = client.post("/api/jobs/queue_job_2/cancel")
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == "failed"
    assert cancel_resp.json()["stage"] == "cancelled"
    assert client.post("/api/jobs/queue_job_2/cancel").status_code == 409
