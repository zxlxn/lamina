from __future__ import annotations

import json
import os
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from app.config import (
    Settings,
    configure_torch_runtime,
    resolve_ffmpeg_bin,
    resolve_torch_device,
)
from app.main import create_app
from app.schemas import MidiCleanOptions
from app.services.audio_metadata import probe_audio_metadata
from app.services.cache import CacheManager, compute_sha256_file
from app.services.job_manager import JobManager
from app.services.midi import compute_midi_options_hash, run_midi_transcription_pipeline
from app.services.midi.cleaner import clean_notes
from app.services.midi.dettato_transcriber import (
    DETTATO_SR,
    DettatoPitchedTranscriber,
    JobPausedException,
)
from app.services.midi.exporter import write_multitrack_midi, write_notes_json
from app.services.midi.fretboard_optimizer import (
    detect_guitar_tuning,
    optimize_fretboard,
)
from app.services.midi.types import NoteEvent
from app.services.music_analysis import (
    normalize_octave_bpm,
    refine_music_analysis_from_stems,
)
from app.services.separation.guitar_stereo_split import split_stereo_guitar_audio


def _write_wav_f32(path: Path, samples: np.ndarray, sr: int = 44100) -> None:
    arr = np.asarray(samples, dtype=np.float32)
    if arr.ndim == 1:
        channels = 1
        interleaved = arr
    else:
        channels = arr.shape[0]
        interleaved = arr.T.reshape(-1)
    clipped = np.clip(interleaved, -1.0, 1.0)
    pcm = (clipped * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def test_resolve_torch_device_priority_and_cpu_threads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import torch

    monkeypatch.setattr(torch.cuda, "is_available", lambda: True)
    monkeypatch.setattr(torch.backends.mps, "is_available", lambda: True)
    assert resolve_torch_device() == "cuda"

    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    assert resolve_torch_device() == "mps"

    monkeypatch.setattr(torch.backends.mps, "is_available", lambda: False)
    assert resolve_torch_device() == "cpu"

    recorded_threads: list[int] = []
    monkeypatch.setattr(torch, "set_num_threads", lambda n: recorded_threads.append(int(n)))
    monkeypatch.setenv("LAMINA_CPU_THREADS", "3")
    assert configure_torch_runtime("cpu") == "cpu"
    assert recorded_threads[-1] == 3

    monkeypatch.delenv("LAMINA_CPU_THREADS", raising=False)
    monkeypatch.setattr(os, "cpu_count", lambda: 8)
    assert configure_torch_runtime("cpu") == "cpu"
    assert recorded_threads[-1] == 6


def test_normalize_octave_bpm_and_refine_from_stems(tmp_path: Path) -> None:
    assert normalize_octave_bpm(60.0) == pytest.approx(120.0)
    assert normalize_octave_bpm(220.0) == pytest.approx(110.0)
    assert normalize_octave_bpm(128.0) == pytest.approx(128.0)

    sr = 22050
    dur = 12.0
    t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)

    # 120 BPM drum clicks every 0.5s starting at 0.25s
    drums = np.zeros_like(t)
    for beat_idx in range(int(dur / 0.5)):
        start_t = 0.25 + beat_idx * 0.5
        idx0 = int(start_t * sr)
        burst_len = min(int(0.045 * sr), t.size - idx0)
        if burst_len > 0:
            bt = np.linspace(0.0, burst_len / sr, burst_len, endpoint=False)
            accent = 0.9 if beat_idx % 4 == 0 else 0.65
            drums[idx0 : idx0 + burst_len] += (
                accent * np.exp(-bt * 45.0) * np.sin(2 * np.pi * 110.0 * bt)
            ).astype(np.float32)

    # Bass playing strong A2 (110 Hz) on downbeats + E2 (82.41 Hz)
    bass = (0.35 * np.sin(2 * np.pi * 110.0 * t)).astype(np.float32)
    # Harmonic guitar/piano playing A minor triad (A3=220, C4=261.63, E4=329.63)
    piano = (
        0.25 * np.sin(2 * np.pi * 220.0 * t)
        + 0.22 * np.sin(2 * np.pi * 261.63 * t)
        + 0.22 * np.sin(2 * np.pi * 329.63 * t)
    ).astype(np.float32)

    stem_paths: dict[str, Path] = {}
    for name, audio in (
        ("drums", drums),
        ("bass", bass),
        ("guitar", piano),
        ("piano", piano),
        ("vocals", np.zeros_like(t)),
        ("other", np.zeros_like(t)),
    ):
        p = tmp_path / f"{name}.wav"
        _write_wav_f32(p, audio, sr=sr)
        stem_paths[name] = p

    refined = refine_music_analysis_from_stems(stem_paths, ffmpeg_bin=resolve_ffmpeg_bin())
    assert 115.0 <= refined.bpm <= 125.0
    assert len(refined.beat_times) >= 12
    # Should distinguish A minor from relative C major via A2 bass root emphasis
    assert refined.key_tonic == "A"
    assert refined.key_mode == "minor"


def test_clean_notes_real_beat_grid_and_patch_analysis_api(
    tmp_settings: Settings, sample_wav_path: Path
) -> None:
    beats = [0.25, 0.75, 1.25, 1.75]
    notes = [NoteEvent(pitch=64, start=0.51, end=0.74, velocity=95)]
    cleaned, _stats = clean_notes(
        notes=notes,
        bpm=120.0,
        key_tonic="C",
        key_mode="major",
        ghost_note_cut=True,
        ghost_note_min_ms=50,
        quantize="1/8",
        key_snap=False,
        beat_times=beats,
        downbeat_offset=0.25,
    )
    # 0.25 + (0.75 - 0.25)/2 = 0.50 (aligned to detected beat_times instead of 0.00)
    assert cleaned[0].start == pytest.approx(0.50, abs=1e-4)
    assert cleaned[0].end == pytest.approx(0.75, abs=1e-4)

    app = create_app(tmp_settings)
    from fastapi.testclient import TestClient

    with TestClient(app) as client:
        cache: CacheManager = app.state.cache
        wav_copy = tmp_settings.uploads_dir / "patch_song.wav"
        wav_copy.write_bytes(sample_wav_path.read_bytes())
        sha256 = compute_sha256_file(wav_copy)
        meta = probe_audio_metadata(wav_copy)
        cache.save_upload(sha256, wav_copy, ".wav", "patch_song.wav", meta)

        stems_dir_patch = cache.get_stems_dir(sha256, "htdemucs_6s")
        stems_dir_patch.mkdir(parents=True, exist_ok=True)
        for stem_name in ("vocals", "drums", "bass", "guitar", "piano", "other"):
            _write_wav_f32(
                stems_dir_patch / f"{stem_name}.wav",
                np.zeros(4410, dtype=np.float32),
                sr=44100,
            )

        cache.save_job_result(
            sha256,
            "separate_stems__htdemucs_6s",
            {
                "sha256": sha256,
                "engine": "htdemucs_6s",
                "bpm": 100.0,
                "key_tonic": "C",
                "key_mode": "major",
                "key_label": "C major",
                "key_confidence": 0.85,
                "beat_times": [0.20, 0.80, 1.40],
                "downbeat_offset": 0.20,
                "tuning_cents": 0.0,
                "stems": {},
                "peaks": {},
            },
        )

        opts = MidiCleanOptions(quantize="1/8")
        opts_hash = compute_midi_options_hash(opts)
        seeded_tracks = {
            "guitar": [NoteEvent(pitch=64, start=0.22, end=0.52, velocity=96)],
        }
        write_notes_json(
            tracks_notes=seeded_tracks,
            metadata_summary={
                "sha256": sha256,
                "bpm": 100.0,
                "key_tonic": "C",
                "key_mode": "major",
                "key_label": "C major",
                "options": opts.model_dump(),
            },
            output_path=cache.get_midi_notes_json_path(sha256, opts_hash),
        )
        write_multitrack_midi(
            tracks_notes=seeded_tracks,
            bpm=100.0,
            output_path=cache.get_midi_multitrack_path(sha256, opts_hash),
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
                "bpm": 100.0,
                "key_tonic": "C",
                "key_mode": "major",
                "key_label": "C major",
                "multitrack_download_url": f"/api/midi/{sha256}/download/all?options_hash={opts_hash}",
                "daw_pack_download_url": f"/api/midi/{sha256}/download/daw-pack?options_hash={opts_hash}",
                "tracks": [
                    {
                        "track": "guitar",
                        "program": 29,
                        "is_drum": False,
                        "note_count": 1,
                        "raw_note_count": 1,
                        "removed_ghost_notes": 0,
                        "snapped_key_notes": 0,
                        "backend": "dettato_cpu",
                        "backend_detail": "test",
                        "download_url": f"/api/midi/{sha256}/download/guitar?options_hash={opts_hash}",
                    }
                ],
            },
        )
        cache.save_latest_midi_hash(sha256, opts_hash)

        # 2x BPM -> subdivides beat_times and switches key to A minor
        resp = client.patch(
            f"/api/tracks/{sha256}/analysis",
            json={
                "bpm": 200.0,
                "key_tonic": "A",
                "key_mode": "minor",
                "requantize_midi": True,
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["bpm"] == 200.0
        assert body["key_label"] == "A minor"
        assert body["midi_requantized"] is True

        sep_after = cache.get_job_result(sha256, "separate_stems__htdemucs_6s")
        assert sep_after is not None
        assert sep_after["beat_times"] == [0.20, 0.50, 0.80, 1.10, 1.40, 1.70]
        assert sep_after["downbeat_offset"] == 0.20

        # 0.5x back -> downsamples beat_times without stretching timestamps
        resp2 = client.patch(
            f"/api/tracks/{sha256}/analysis",
            json={
                "bpm": 100.0,
                "key_tonic": "A",
                "key_mode": "minor",
                "requantize_midi": False,
            },
        )
        assert resp2.status_code == 200
        sep_halved = cache.get_job_result(sha256, "separate_stems__htdemucs_6s")
        assert sep_halved is not None
        assert sep_halved["beat_times"] == [0.20, 0.80, 1.40]


def test_guitar_stereo_split_and_mono_fallback(tmp_path: Path) -> None:
    sr = 44100
    dur = 2.0
    t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)

    # Dual simultaneous panned guitars at distinct frequencies: L=220 Hz, R=329.63 Hz
    g_left = (0.45 * np.sin(2 * np.pi * 220.0 * t)).astype(np.float32)
    g_right = (0.45 * np.sin(2 * np.pi * 329.63 * t)).astype(np.float32)
    stereo_dual = np.stack([g_left, g_right], axis=0)

    dual_dir = tmp_path / "dual"
    dual_dir.mkdir()
    dual_wav = dual_dir / "guitar.wav"
    _write_wav_f32(dual_wav, stereo_dual, sr=sr)

    split_res = split_stereo_guitar_audio(
        dual_wav, dual_dir, ffmpeg_bin=resolve_ffmpeg_bin()
    )
    assert split_res.is_stereo_split is True
    assert split_res.guitar_left_path is not None and split_res.guitar_left_path.exists()
    assert split_res.guitar_right_path is not None and split_res.guitar_right_path.exists()

    # Mono-centered guitar (L == R) must fall back (is_stereo_split=False)
    mono_dir = tmp_path / "mono"
    mono_dir.mkdir()
    mono_wav = mono_dir / "guitar.wav"
    _write_wav_f32(mono_wav, np.stack([g_left, g_left], axis=0), sr=sr)

    mono_res = split_stereo_guitar_audio(
        mono_wav, mono_dir, ffmpeg_bin=resolve_ffmpeg_bin()
    )
    assert mono_res.is_stereo_split is False
    assert mono_res.guitar_left_path is None
    assert mono_res.guitar_right_path is None


def test_fretboard_optimizer_v11_tunings_power_chord_and_continuity() -> None:
    # 1) Auto Drop D tuning detection when D2 (38) + A2 (45) + D3 (50) appear
    drop_d_notes = [
        NoteEvent(pitch=38, start=0.0, end=0.5, velocity=100),
        NoteEvent(pitch=45, start=0.0, end=0.5, velocity=100),
        NoteEvent(pitch=50, start=0.0, end=0.5, velocity=100),
        NoteEvent(pitch=38, start=0.5, end=1.0, velocity=100),
    ]
    assert detect_guitar_tuning(drop_d_notes) == "drop_d"
    fretted_dd = optimize_fretboard(drop_d_notes, instrument="guitar")
    assert all(fn.fret == 0 for fn in fretted_dd)
    assert {fn.string for fn in fretted_dd[:3]} == {4, 5, 6}

    # 2) Standard tuning E5 power chord (E2=40, B2=47, E3=52)
    e5_notes = [
        NoteEvent(pitch=40, start=0.0, end=0.5, velocity=100),
        NoteEvent(pitch=47, start=0.0, end=0.5, velocity=100),
        NoteEvent(pitch=52, start=0.0, end=0.5, velocity=100),
    ]
    fretted_e5 = optimize_fretboard(e5_notes, instrument="guitar", tuning_id="standard")
    by_str_e5 = {fn.string: fn.fret for fn in fretted_e5}
    assert by_str_e5 == {6: 0, 5: 2, 4: 2}

    # 3) Same-pitch rapid repetition stays on same string & keeps compact position
    # Establish position at fret 5 (A3 on string 3 fret 2? No, string 4 fret 7 or A2=45 on string 6 fret 5),
    # then repeat B3 (59) or A3 (57) rapidly (dt=0.12s) -> consecutive repeats stay identical
    riff = [
        NoteEvent(pitch=55, start=0.00, end=0.10, velocity=95),
        NoteEvent(pitch=57, start=0.12, end=0.22, velocity=95),
        NoteEvent(pitch=57, start=0.24, end=0.34, velocity=95),
        NoteEvent(pitch=57, start=0.36, end=0.46, velocity=95),
        NoteEvent(pitch=59, start=0.48, end=0.58, velocity=95),
    ]
    fretted_riff = optimize_fretboard(riff, instrument="guitar", tuning_id="standard")
    a3_strings = {(fn.string, fn.fret) for fn in fretted_riff[1:4]}
    assert len(a3_strings) == 1
    assert max(fn.fret for fn in fretted_riff) - min(fn.fret for fn in fretted_riff) <= 4


def test_midi_checkpoint_pause_and_resume_lifecycle(
    tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Part A: DettatoPitchedTranscriber pauses at chunk boundary, saves checkpoint.json,
    # and resumes via run_transcription_pipeline skipping chunk 0.
    class _FakeTranscriber:
        calls: list[int] = []

        def run(self, chunk: np.ndarray, **_kwargs: Any):
            self.calls.append(int(chunk.size))
            return {"chunk_len": int(chunk.size)}, {"hidden": "ok"}

    class _FakeRepairer:
        def from_run(self, _transcriber: Any, maps: dict[str, int], _hidden: Any):
            return (
                {
                    "onset": np.array([0.2], dtype=np.float32),
                    "offset": np.array([0.6], dtype=np.float32),
                    "pitch": np.array([64], dtype=np.int32),
                    "score": np.array([0.92], dtype=np.float32),
                },
                None,
                {},
            )

    fake_t = _FakeTranscriber()
    fake_r = _FakeRepairer()
    runner = DettatoPitchedTranscriber(
        device="cpu",
        transcriber=fake_t,
        repairer=fake_r,
        chunk_seconds=2.0,
        overlap_seconds=0.5,
    )

    sr = DETTATO_SR
    t = np.linspace(0.0, 3.5, int(sr * 3.5), endpoint=False, dtype=np.float32)
    tone = (0.4 * np.sin(2 * np.pi * 329.63 * t)).astype(np.float32)
    stems_dir = tmp_settings.cache_dir / "pause_resume_stems"
    stems_dir.mkdir(parents=True)
    stem_paths: dict[str, Path] = {}
    for name in ("vocals", "drums", "bass", "guitar", "piano", "other"):
        p = stems_dir / f"{name}.wav"
        _write_wav_f32(p, tone if name == "guitar" else np.zeros_like(t), sr=sr)
        stem_paths[name] = p

    control_dir = tmp_settings.jobs_dir / "test_pause_job"
    control_dir.mkdir(parents=True)
    checkpoint_path = control_dir / "checkpoint.json"
    pause_flag_path = control_dir / "pause.flag"

    monkeypatch.setattr(
        "app.services.midi.DettatoPitchedTranscriber",
        lambda *a, **kw: runner,
    )
    monkeypatch.setattr("app.services.midi.is_dettato_available", lambda: True)
    monkeypatch.setenv("LAMINA_FORCE_DSP_MIDI", "0")

    # Add a close() no-op on runner so cleanup works smoothly
    runner.close = lambda: None  # type: ignore[attr-defined]

    original_run = fake_t.run

    def _run_and_trigger_pause(chunk: np.ndarray, **kwargs: Any):
        res = original_run(chunk, **kwargs)
        # Simulate user clicking Pause right as chunk 0 completes
        pause_flag_path.write_text("1", encoding="utf-8")
        return res

    fake_t.run = _run_and_trigger_pause  # type: ignore[method-assign]

    opts = MidiCleanOptions(midi_engine="dettato", multi_guitar_split=False)
    midi_out_dir = tmp_settings.cache_dir / "midi_out"
    with pytest.raises(JobPausedException):
        run_midi_transcription_pipeline(
            sha256="a" * 64,
            stem_paths=stem_paths,  # type: ignore[arg-type]
            midi_dir=midi_out_dir,
            options=opts,
            bpm=120.0,
            key_tonic="C",
            key_mode="major",
            key_label="C major",
            ffmpeg_bin=resolve_ffmpeg_bin(),
            checkpoint_path=checkpoint_path,
            pause_flag_path=pause_flag_path,
        )

    assert checkpoint_path.exists()
    ckpt = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    assert "0" in ckpt["in_progress"]["chunks"]
    assert len(fake_t.calls) == 1

    # Resume: remove pause flag and restore non-pausing run -> chunk 0 skipped, only chunk 1 inferred
    pause_flag_path.unlink()
    fake_t.calls.clear()
    fake_t.run = original_run  # type: ignore[method-assign]

    res = run_midi_transcription_pipeline(
        sha256="a" * 64,
        stem_paths=stem_paths,  # type: ignore[arg-type]
        midi_dir=midi_out_dir,
        options=opts,
        bpm=120.0,
        key_tonic="C",
        key_mode="major",
        key_label="C major",
        ffmpeg_bin=resolve_ffmpeg_bin(),
        checkpoint_path=checkpoint_path,
        pause_flag_path=pause_flag_path,
    )
    assert len(fake_t.calls) == 1  # Only chunk 1 executed on resume
    assert res["tracks"][0]["track"] in (
        "vocals",
        "guitar",
        "guitar_lead",
        "drums",
        "bass",
        "piano",
        "other",
    )

    # Part B: JobManager pause_job -> "paused" & API /resume -> queued/succeeded
    cache = CacheManager(tmp_settings.cache_dir)
    wav_copy = tmp_settings.uploads_dir / "mgr_pause.wav"
    _write_wav_f32(wav_copy, np.zeros(44100, dtype=np.float32), sr=44100)
    sha_mgr = compute_sha256_file(wav_copy)
    meta = probe_audio_metadata(wav_copy)
    cache.save_upload(sha_mgr, wav_copy, ".wav", "mgr_pause.wav", meta)

    stems_dir_mgr = cache.get_stems_dir(sha_mgr, "htdemucs_6s")
    stems_dir_mgr.mkdir(parents=True, exist_ok=True)
    for stem_name in ("vocals", "drums", "bass", "guitar", "piano", "other"):
        _write_wav_f32(
            stems_dir_mgr / f"{stem_name}.wav",
            np.zeros(16000, dtype=np.float32),
            sr=16000,
        )

    manager = JobManager(
        cache=cache,
        jobs_dir=tmp_settings.jobs_dir,
        ffprobe_bin=tmp_settings.ffprobe_bin,
        max_duration_seconds=tmp_settings.max_duration_seconds,
    )
    try:
        j1 = manager.submit_job(
            sha_mgr,
            "separate_stems",
            force=True,
            options={"engine": "htdemucs_6s"},
        )
        j2 = manager.submit_job(
            sha_mgr,
            "transcribe_midi",
            force=True,
            options=MidiCleanOptions().model_dump(),
        )
        # While j2 is queued behind j1, pause j2 -> transitions immediately to paused
        paused = manager.pause_job(j2.job_id)
        assert paused.status == "paused"

        # Cancel blocking j1 then resume j2
        manager.cancel_job(j1.job_id)
        resumed = manager.resume_job(j2.job_id)
        assert resumed.status in ("queued", "running", "failed", "succeeded")
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            cur = manager.get_job(j2.job_id)
            if cur and cur.status != "queued":
                break
            time.sleep(0.05)
    finally:
        manager.shutdown()
