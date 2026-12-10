from __future__ import annotations

import io
import json
import os
import time
import urllib.parse
import wave
import zipfile
from pathlib import Path

import numpy as np
import pretty_midi
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.schemas import AudioMetadata, STEM_NAMES
from app.services.cache import CacheManager, compute_sha256_file


def _write_stereo_chord_and_melody_wav(path: Path) -> None:
    sr = 44100
    duration = 1.6
    t = np.linspace(0.0, duration, int(sr * duration), endpoint=False)
    # Low chord (A2 110Hz + E3 164.81Hz) + High lead (E5 659.25Hz)
    sig = (
        0.25 * np.sin(2.0 * np.pi * 110.0 * t)
        + 0.20 * np.sin(2.0 * np.pi * 164.81 * t)
        + 0.30 * np.sin(2.0 * np.pi * 659.25 * t)
    )
    stereo = np.stack([sig, sig], axis=1)
    pcm = np.clip(stereo * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _write_tone_wav(path: Path, freq_hz: float) -> None:
    sr = 44100
    duration = 1.6
    t = np.linspace(0.0, duration, int(sr * duration), endpoint=False)
    mono = 0.35 * np.sin(2.0 * np.pi * freq_hz * t)
    stereo = np.stack([mono, mono], axis=1)
    pcm = np.clip(stereo * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _write_drums_wav(path: Path) -> None:
    sr = 44100
    duration = 1.6
    t = np.linspace(0.0, duration, int(sr * duration), endpoint=False)
    mono = np.zeros_like(t)
    for t0, freq in [(0.2, 80.0), (0.7, 350.0), (1.2, 8500.0)]:
        mask = (t >= t0) & (t < t0 + 0.12)
        dt = t[mask] - t0
        mono[mask] += 0.8 * np.sin(2.0 * np.pi * freq * dt) * np.exp(-25.0 * dt)
    stereo = np.stack([mono, mono], axis=1)
    pcm = np.clip(stereo * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _seed_separated_track(
    settings: Settings,
    tmp_path: Path,
    filename: str = "밤양갱_桜テスト.wav",
) -> str:
    cache = CacheManager(settings.cache_dir)
    src = tmp_path / "src.wav"
    _write_tone_wav(src, 440.0)
    sha256 = compute_sha256_file(src)
    meta = AudioMetadata(
        format="wav",
        duration_seconds=1.6,
        sample_rate=44100,
        channels=2,
        file_size_bytes=src.stat().st_size,
        extractor="soundfile",
        probe_ms=1.0,
    )
    cache.save_upload(sha256, src, ".wav", filename, meta)

    stems_dir = cache.get_stems_dir(sha256, "htdemucs_6s")
    stems_dir.mkdir(parents=True, exist_ok=True)
    _write_tone_wav(stems_dir / "vocals.wav", 440.0)
    _write_drums_wav(stems_dir / "drums.wav")
    _write_tone_wav(stems_dir / "bass.wav", 110.0)
    _write_stereo_chord_and_melody_wav(stems_dir / "guitar.wav")
    _write_tone_wav(stems_dir / "piano.wav", 523.25)
    _write_tone_wav(stems_dir / "other.wav", 329.63)

    cache.save_job_result(
        sha256,
        "separate_stems__htdemucs_6s",
        {
            "sha256": sha256,
            "engine": "htdemucs_6s",
            "bpm": 120.0,
            "key_tonic": "A",
            "key_mode": "minor",
            "key_label": "A minor",
            "key_confidence": 0.9,
            "stems": {s: f"/api/audio/{sha256}/stems/{s}" for s in STEM_NAMES},
            "peaks": {s: [0.5] * 60 for s in STEM_NAMES},
        },
    )
    return sha256


def _poll_job(client: TestClient, job_id: str, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = client.get(f"/api/jobs/{job_id}")
        assert resp.status_code == 200
        data = resp.json()
        if data["status"] in ("succeeded", "failed"):
            return data
        time.sleep(0.05)
    raise TimeoutError(f"Job {job_id} timed out")


def test_midi_job_cache_notes_json_and_daw_zip_pack(
    client: TestClient,
    tmp_settings: Settings,
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("LAMINA_FORCE_DSP_MIDI", "1")
    sha256 = _seed_separated_track(tmp_settings, tmp_path)

    opts = {
        "midi_engine": "basic_pitch",
        "separation_engine": "htdemucs_6s",
        "ghost_note_cut": True,
        "ghost_note_min_ms": 50.0,
        "quantize": "1/16",
        "multi_guitar_split": True,
    }
    create_resp = client.post(
        "/api/jobs",
        json={"sha256": sha256, "job_type": "transcribe_midi", "options": opts},
    )
    assert create_resp.status_code == 202, create_resp.text
    job_id = create_resp.json()["job_id"]

    done = _poll_job(client, job_id)
    assert done["status"] == "succeeded", done
    assert done["worker_pid"] != os.getpid()
    assert done["cached"] is False

    res = done["result"]
    assert res["backend"] == "dsp_fallback"
    assert res["midi_engine"] == "basic_pitch"
    assert res["options"]["guitar_de_distortion"] is True
    assert res["options"]["key_snap_guitar_bass"] is False
    assert res["bpm"] == 120.0
    assert res["key_label"] == "A minor"
    options_hash = res["options_hash"]
    assert isinstance(options_hash, str) and len(options_hash) > 0

    track_names = [t["track"] for t in res["tracks"]]
    assert "guitar_lead" in track_names
    assert "guitar_rhythm" in track_names
    assert "drums" in track_names

    # Verify M4 notes.json exists on disk with expected structure
    notes_json = Path(res["notes_json_path"])
    assert notes_json.exists()
    notes_payload = json.loads(notes_json.read_text(encoding="utf-8"))
    assert "tracks" in notes_payload
    assert "guitar_lead" in notes_payload["tracks"]
    for track_notes in notes_payload["tracks"].values():
        for note in track_notes:
            assert {"pitch", "start", "end", "velocity", "pan_score"} <= set(note.keys())

    # Cache hit on identical options
    cached_resp = client.post(
        "/api/jobs",
        json={"sha256": sha256, "job_type": "transcribe_midi", "options": opts},
    )
    assert cached_resp.status_code == 202
    assert cached_resp.json()["cached"] is True
    assert cached_resp.json()["stage"] == "cache_hit"

    # Cache miss when quantize option changes
    opts_q8 = {**opts, "quantize": "1/8"}
    miss_resp = client.post(
        "/api/jobs",
        json={"sha256": sha256, "job_type": "transcribe_midi", "options": opts_q8},
    )
    assert miss_resp.status_code == 202
    assert miss_resp.json()["cached"] is False
    done_q8 = _poll_job(client, miss_resp.json()["job_id"])
    assert done_q8["status"] == "succeeded"
    assert done_q8["result"]["options_hash"] != options_hash

    # Multitrack download route (must not collide with /{track})
    multi_resp = client.get(
        f"/api/midi/{sha256}/download/all-multitrack?options_hash={options_hash}"
    )
    assert multi_resp.status_code == 200, multi_resp.text
    assert multi_resp.headers["content-type"].startswith("audio/midi")
    assert (
        urllib.parse.quote("밤양갱_桜テスト_all_multitrack.mid", safe="")
        in multi_resp.headers["content-disposition"]
    )
    pm = pretty_midi.PrettyMIDI(io.BytesIO(multi_resp.content))
    assert len(pm.instruments) >= 6
    assert any(inst.is_drum for inst in pm.instruments)
    _times, tempi = pm.get_tempo_changes()
    assert tempi[0] == pytest.approx(120.0, abs=1.0)

    # Individual guitar_lead / guitar_rhythm downloads
    for sub_track in ("guitar_lead", "guitar_rhythm"):
        tr_resp = client.get(
            f"/api/midi/{sha256}/download/{sub_track}?options_hash={options_hash}"
        )
        assert tr_resp.status_code == 200, tr_resp.text
        assert (
            urllib.parse.quote(f"밤양갱_桜テスト_{sub_track}.mid", safe="")
            in tr_resp.headers["content-disposition"]
        )
        pretty_midi.PrettyMIDI(io.BytesIO(tr_resp.content))

    # DAW one-click ZIP pack download
    zip_resp = client.get(
        f"/api/midi/{sha256}/export-daw-pack?engine=htdemucs_6s&options_hash={options_hash}"
    )
    assert zip_resp.status_code == 200, zip_resp.text
    assert zip_resp.headers["content-type"].startswith("application/zip")
    assert (
        urllib.parse.quote("밤양갱_桜テスト_DAW_Pack.zip", safe="")
        in zip_resp.headers["content-disposition"]
    )

    with zipfile.ZipFile(io.BytesIO(zip_resp.content), "r") as zf:
        names = set(zf.namelist())
        for idx, stem in enumerate(STEM_NAMES, start=1):
            assert f"stems/0{idx}_{stem}.wav" in names
        assert any(n.endswith("_all_multitrack.mid") for n in names)
        assert "README_DAW.txt" in names


def test_midi_engines_endpoint_and_engine_alias(client: TestClient) -> None:
    resp = client.get("/api/midi/engines")
    assert resp.status_code == 200
    engines = resp.json()
    by_id = {e["id"]: e for e in engines}
    assert "dettato" in by_id
    assert "basic_pitch" in by_id
    assert by_id["dettato"]["available"] is True
    assert by_id["basic_pitch"]["available"] is True
