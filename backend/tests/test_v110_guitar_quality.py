from __future__ import annotations

import importlib.util
import logging
import os
import sys
import time
import types
import wave
from pathlib import Path

import numpy as np
import pytest

from app.config import Settings, resolve_default_separation_engine, resolve_ffmpeg_bin
from app.main import create_app
from app.schemas import MidiCleanOptions, STEM_NAMES
from app.services.audio_metadata import probe_audio_metadata
from app.services.cache import CacheManager, compute_sha256_file
from app.services.instrument_detector import analyze_instrument_presence
from app.services.job_manager import JobManager
from app.services.midi import run_midi_transcription_pipeline
from app.services.midi.dettato_transcriber import JobPausedException
from app.services.midi.guitar_ensemble import (
    cross_validate_guitar_notes,
    ensemble_validate_guitar_notes,
)
from app.services.midi.guitar_preprocess import (
    classify_guitar_tone,
    suppress_guitar_overtone_ghosts,
)
from app.services.midi.multi_guitar_split import (
    rebalance_guitar_roles,
    split_guitar_notes,
)
from app.services.midi.pitched_transcriber import select_onnx_providers
from app.services.midi.types import NoteEvent
from app.services.separation.bs_roformer_sw_engine import BsRoformerSwEngine
from app.services.separation.guitar_stereo_split import split_stereo_guitar_audio


def _write_wav(path: Path, samples: np.ndarray, sr: int = 44100) -> None:
    arr = np.asarray(samples, dtype=np.float32)
    if arr.ndim == 1:
        arr = np.stack([arr, arr], axis=0)
    interleaved = np.clip(arr.T.reshape(-1), -1.0, 1.0)
    pcm = (interleaved * 32767.0).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(arr.shape[0])
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _band_energy(wav_path: Path, f_lo: float, f_hi: float, t0: float, t1: float) -> float:
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        frames = wf.readframes(wf.getnframes())
    pcm = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32767.0
    if ch > 1:
        pcm = pcm.reshape(-1, ch).mean(axis=1)
    seg = pcm[int(t0 * sr) : int(t1 * sr)]
    spec = np.fft.rfft(seg)
    freqs = np.fft.rfftfreq(seg.size, 1.0 / sr)
    mask = (freqs >= f_lo) & (freqs <= f_hi)
    return float(np.sum(np.abs(spec[mask]) ** 2))


def test_instrument_detector_bleed_filter_and_guitar_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sr = 44100
    dur = 2.0
    t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
    rng = np.random.default_rng(42)

    drums = (0.35 * np.sin(2.0 * np.pi * 100.0 * t)).astype(np.float32)
    bass = (0.30 * np.sin(2.0 * np.pi * 82.4 * t)).astype(np.float32)
    guitar_mono = (0.35 * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)
    # Ultra-faint instrumental residual bleed only (< -28 dB and < -42 dBFS)
    vocal_bleed = (
        0.004 * np.sin(2.0 * np.pi * 6800.0 * t)
        + 0.002 * rng.standard_normal(t.size).astype(np.float32)
    ).astype(np.float32)

    stems_dir = tmp_path / "inst_stems"
    stem_paths: dict[str, Path] = {}
    for name, sig in (
        ("drums", drums),
        ("bass", bass),
        ("guitar", guitar_mono),
        ("vocals", vocal_bleed),
        ("piano", np.zeros_like(t)),
        ("other", np.zeros_like(t)),
    ):
        p = stems_dir / f"{name}.wav"
        _write_wav(p, sig, sr=sr)
        stem_paths[name] = p

    report = analyze_instrument_presence(stem_paths, ffmpeg_bin=resolve_ffmpeg_bin())
    assert report.stems["vocals"].present is False
    assert report.stems["piano"].present is False
    assert report.stems["guitar"].present is True
    assert report.guitar_count == 1
    assert "vocals" in report.skipped_midi_stems
    assert "piano" in report.skipped_midi_stems

    # Skip check in MIDI pipeline: skipped stems are excluded, override force_transcribe_stems includes them
    monkeypatch.setenv("LAMINA_FORCE_DSP_MIDI", "1")
    midi_out = tmp_path / "midi_skip"
    res_skip = run_midi_transcription_pipeline(
        sha256="b" * 64,
        stem_paths=stem_paths,  # type: ignore[arg-type]
        midi_dir=midi_out,
        options=MidiCleanOptions(midi_engine="basic_pitch", multi_guitar_split=True),
        bpm=120.0,
        key_tonic="C",
        key_mode="major",
        key_label="C major",
        ffmpeg_bin=resolve_ffmpeg_bin(),
        instrument_presence=report.model_dump(),
    )
    assert "vocals" in res_skip["skipped_stems"]
    assert all(tr["track"] != "vocals" for tr in res_skip["tracks"])
    # Single guitar song stays as single 'guitar' track rather than forced 2-guitar split
    assert any(tr["track"] == "guitar" for tr in res_skip["tracks"])

    res_forced = run_midi_transcription_pipeline(
        sha256="b" * 64,
        stem_paths=stem_paths,  # type: ignore[arg-type]
        midi_dir=tmp_path / "midi_forced",
        options=MidiCleanOptions(
            midi_engine="basic_pitch",
            force_transcribe_stems=["vocals"],
        ),
        bpm=120.0,
        key_tonic="C",
        key_mode="major",
        key_label="C major",
        ffmpeg_bin=resolve_ffmpeg_bin(),
        instrument_presence=report.model_dump(),
    )
    assert "vocals" not in res_forced["skipped_stems"]

    # Rock / husky / reverb vocals (noisy overtones, moderate level) -> MUST stay vocals.present == True
    husky_reverb_vocals = (
        0.12 * np.sin(2.0 * np.pi * 380.0 * t)
        + 0.08 * np.sin(2.0 * np.pi * 1900.0 * t)
        + 0.06 * rng.standard_normal(t.size).astype(np.float32)
    ).astype(np.float32)
    _write_wav(stem_paths["vocals"], husky_reverb_vocals, sr=sr)
    report_husky = analyze_instrument_presence(stem_paths, ffmpeg_bin=resolve_ffmpeg_bin())
    assert report_husky.stems["vocals"].present is True

    # Real vocal formants -> vocals.present is True; dual stereo guitar -> guitar_count == 2
    real_vocals = (
        0.30 * np.sin(2.0 * np.pi * 440.0 * t)
        + 0.22 * np.sin(2.0 * np.pi * 880.0 * t)
        + 0.14 * np.sin(2.0 * np.pi * 1320.0 * t)
    ).astype(np.float32)
    dual_guitar = np.stack(
        [
            0.35 * np.sin(2.0 * np.pi * 196.0 * t),
            0.35 * np.sin(2.0 * np.pi * 329.63 * t),
        ],
        axis=0,
    ).astype(np.float32)
    _write_wav(stem_paths["vocals"], real_vocals, sr=sr)
    _write_wav(stem_paths["guitar"], dual_guitar, sr=sr)

    report_dual = analyze_instrument_presence(stem_paths, ffmpeg_bin=resolve_ffmpeg_bin())
    assert report_dual.stems["vocals"].present is True
    assert report_dual.guitar_count == 2
    assert report_dual.guitar_mix_archetype == "panned_twin"

    # Silent guitar -> guitar_count == 0
    _write_wav(stem_paths["guitar"], np.zeros_like(t), sr=sr)
    report_none = analyze_instrument_presence(stem_paths, ffmpeg_bin=resolve_ffmpeg_bin())
    assert report_none.stems["guitar"].present is False
    assert report_none.guitar_count == 0


def test_classify_guitar_tone_and_overtone_ghost_suppression() -> None:
    sr = 16000
    t = np.linspace(0.0, 2.0, sr * 2, endpoint=False, dtype=np.float32)
    clean_sig = (0.4 * np.sin(2.0 * np.pi * 330.0 * t)).astype(np.float32)
    assert classify_guitar_tone(clean_sig, sr=sr) == "clean_acoustic"

    # Hard-clipped distorted electric guitar waveform with strong high harmonics
    raw_wave = (
        1.8 * np.sin(2.0 * np.pi * 110.0 * t)
        + 1.2 * np.sin(2.0 * np.pi * 165.0 * t)
        + 0.7 * np.sin(2.0 * np.pi * 220.0 * t)
    )
    distorted_sig = np.tanh(3.5 * raw_wave).astype(np.float32)
    assert classify_guitar_tone(distorted_sig, sr=sr) == "distorted_electric"

    # Power chord E2 (40) + B2 (47) + lower-vel overtone ghosts E3 (+12) & B3 (+19),
    # plus an intentional loud octave chord later at t=1.50
    notes = [
        NoteEvent(pitch=40, start=0.500, end=1.000, velocity=110),
        NoteEvent(pitch=47, start=0.505, end=1.000, velocity=95),   # +7 fifth: MUST keep
        NoteEvent(pitch=52, start=0.508, end=0.950, velocity=68),   # +12 ghost: MUST remove
        NoteEvent(pitch=59, start=0.510, end=0.900, velocity=55),   # +19 ghost: MUST remove
        NoteEvent(pitch=40, start=1.500, end=2.000, velocity=95),
        NoteEvent(pitch=52, start=1.502, end=2.000, velocity=100),  # loud intentional octave: keep
    ]
    cleaned, removed = suppress_guitar_overtone_ghosts(
        notes, tone="distorted_electric", onset_window_ms=20.0
    )
    assert removed == 2
    pitches_at_half = sorted(n.pitch for n in cleaned if abs(n.start - 0.5) < 0.05)
    assert pitches_at_half == [40, 47]
    pitches_at_late = sorted(n.pitch for n in cleaned if abs(n.start - 1.5) < 0.05)
    assert pitches_at_late == [40, 52]


def test_three_zone_guitar_split_isolates_center_solo_to_lead(tmp_path: Path) -> None:
    sr = 44100
    dur = 3.0
    t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)

    # Low/mid L+R rhythm guitars across full duration, plus a dead-center high monophonic solo in [1.0, 2.5]
    rhythm_l = (
        0.25 * np.sin(2.0 * np.pi * 146.83 * t)
        + 0.15 * np.sin(2.0 * np.pi * 440.0 * t)
    )
    rhythm_r = 0.25 * np.sin(2.0 * np.pi * 110.0 * t)

    solo_env = ((t >= 1.0) & (t <= 2.5)).astype(np.float32)
    center_solo = 0.35 * solo_env * np.sin(2.0 * np.pi * 1046.5 * t)

    stereo = np.stack([rhythm_l + center_solo, rhythm_r + center_solo], axis=0).astype(
        np.float32
    )
    out_dir = tmp_path / "zone3"
    guitar_wav = out_dir / "guitar.wav"
    _write_wav(guitar_wav, stereo, sr=sr)

    res = split_stereo_guitar_audio(
        guitar_wav, out_dir, ffmpeg_bin=resolve_ffmpeg_bin(), guitar_count=2
    )
    assert res.is_stereo_split is True
    assert res.center_solo_ratio >= 0.08
    assert res.guitar_left_path is not None
    assert res.guitar_right_path is not None

    lead_wav = res.guitar_left_path if res.lead_side == "left" else res.guitar_right_path
    rhythm_wav = res.guitar_right_path if res.lead_side == "left" else res.guitar_left_path

    solo_in_lead = _band_energy(lead_wav, 980.0, 1120.0, 1.1, 2.4)
    solo_in_rhythm = _band_energy(rhythm_wav, 980.0, 1120.0, 1.1, 2.4)
    assert solo_in_lead > solo_in_rhythm * 4.0

    # When guitar_count == 1, split_stereo_guitar_audio does NOT split and cleans stale outputs
    res_single = split_stereo_guitar_audio(
        guitar_wav, out_dir, ffmpeg_bin=resolve_ffmpeg_bin(), guitar_count=1
    )
    assert res_single.is_stereo_split is False
    assert not (out_dir / "guitar_left.wav").exists()
    assert not (out_dir / "guitar_right.wav").exists()


def test_bs_roformer_sw_fallback_when_unavailable(
    sample_wav_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name: None if name == "audio_separator" else object(),
    )

    def _fake_ht_separate(self, audio_path: Path, output_dir: Path, **_kwargs):
        output_dir.mkdir(parents=True, exist_ok=True)
        out: dict[str, Path] = {}
        for stem in STEM_NAMES:
            p = output_dir / f"{stem}.wav"
            p.write_bytes(sample_wav_path.read_bytes())
            out[stem] = p
        return out

    monkeypatch.setattr(
        "app.services.separation.bs_roformer_sw_engine.Htdemucs6sEngine.separate",
        _fake_ht_separate,
    )

    engine = BsRoformerSwEngine()
    assert engine.is_available() is False
    with caplog.at_level(logging.WARNING):
        stems = engine.separate(sample_wav_path, tmp_path / "bs_out")

    assert engine.fallback_used is True
    assert engine.fallback_reason is not None
    assert set(stems.keys()) == set(STEM_NAMES)
    assert any("falling back" in rec.message.lower() for rec in caplog.records)


def test_double_tracked_guitar_stays_single_guitar(tmp_path: Path) -> None:
    sr = 44100
    dur = 2.4
    t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)

    # Double-tracked single guitar: same rhythmic chord riff played on L & R with ~18ms offset & +6 cents detune
    left = np.zeros_like(t)
    right = np.zeros_like(t)
    riff_hits = [
        (0.10, 146.83, 220.0),
        (0.60, 196.00, 293.66),
        (1.10, 164.81, 246.94),
        (1.60, 146.83, 220.0),
    ]
    detune_ratio = 2.0 ** (6.0 / 1200.0)
    for t0, f1, f2 in riff_hits:
        # Left take
        env_l = np.where((t >= t0) & (t < t0 + 0.40), np.exp(-np.maximum(0.0, t - t0) * 5.0), 0.0)
        left += 0.35 * env_l * (np.sin(2.0 * np.pi * f1 * t) + 0.7 * np.sin(2.0 * np.pi * f2 * t))
        # Right take delayed by 18ms, slightly louder/detuned like realistic L/R double-tracking
        t0_r = t0 + 0.018
        env_r = np.where((t >= t0_r) & (t < t0_r + 0.40), np.exp(-np.maximum(0.0, t - t0_r) * 5.0), 0.0)
        right += 0.28 * env_r * (
            np.sin(2.0 * np.pi * (f1 * detune_ratio) * t + 0.4)
            + 0.7 * np.sin(2.0 * np.pi * (f2 * detune_ratio) * t + 0.7)
        )

    stems_dir = tmp_path / "double_track"
    guitar_wav = stems_dir / "guitar.wav"
    _write_wav(guitar_wav, np.stack([left, right], axis=0), sr=sr)
    stem_paths = {
        "guitar": guitar_wav,
        "drums": stems_dir / "drums.wav",
        "bass": stems_dir / "bass.wav",
        "vocals": stems_dir / "vocals.wav",
        "piano": stems_dir / "piano.wav",
        "other": stems_dir / "other.wav",
    }
    for k, p in stem_paths.items():
        if k != "guitar":
            _write_wav(p, np.zeros_like(t), sr=sr)

    report = analyze_instrument_presence(stem_paths, ffmpeg_bin=resolve_ffmpeg_bin())
    assert report.stems["guitar"].present is True
    assert report.guitar_lr_chroma_corr >= 0.72 or report.guitar_lr_onset_agreement >= 0.70
    assert report.guitar_count == 1

    split_res = split_stereo_guitar_audio(
        guitar_wav, stems_dir, ffmpeg_bin=resolve_ffmpeg_bin()
    )
    assert split_res.is_stereo_split is False
    assert split_res.guitar_left_path is None
    assert split_res.guitar_right_path is None


def test_musical_role_separation_keeps_chords_intact_in_second_guitar() -> None:
    # 1) Full 6-string acoustic chord & power chord stay 100% intact in Second Guitar (rhythm)
    chords = [
        NoteEvent(pitch=40, start=0.0, end=0.8, velocity=95),
        NoteEvent(pitch=47, start=0.01, end=0.8, velocity=92),
        NoteEvent(pitch=52, start=0.015, end=0.8, velocity=90),
        NoteEvent(pitch=56, start=0.02, end=0.8, velocity=88),
        NoteEvent(pitch=59, start=0.025, end=0.8, velocity=86),
        NoteEvent(pitch=64, start=0.03, end=0.8, velocity=85),
    ]
    lead_only, rhythm_only, _ = split_guitar_notes(chords)
    assert lead_only == []
    assert {n.pitch for n in rhythm_only} == {40, 47, 52, 56, 59, 64}

    # 2) Simultaneous power chord + high monophonic solo -> chord in Second Guitar, solo in First Guitar
    mixed = [
        NoteEvent(pitch=40, start=0.0, end=0.8, velocity=95),
        NoteEvent(pitch=47, start=0.0, end=0.8, velocity=92),
        NoteEvent(pitch=52, start=0.0, end=0.8, velocity=90),
        NoteEvent(pitch=76, start=0.0, end=0.4, velocity=110),
        NoteEvent(pitch=79, start=0.4, end=0.8, velocity=112),
    ]
    lead, rhythm, _ = split_guitar_notes(mixed)
    assert {n.pitch for n in lead} == {76, 79}
    assert {n.pitch for n in rhythm} == {40, 47, 52}

    # 3) rebalance_guitar_roles rescues an intact triad wrongly placed on lead & solo placed on rhythm
    raw_lead = [
        NoteEvent(pitch=45, start=1.0, end=1.8, velocity=92),
        NoteEvent(pitch=52, start=1.0, end=1.8, velocity=90),
        NoteEvent(pitch=57, start=1.0, end=1.8, velocity=88),
    ]
    raw_rhythm = [
        NoteEvent(pitch=81, start=1.0, end=1.6, velocity=108),
    ]
    re_lead, re_rhythm, _ = rebalance_guitar_roles(raw_lead, raw_rhythm)
    assert [n.pitch for n in re_lead] == [81]
    assert {n.pitch for n in re_rhythm} == {45, 52, 57}


def test_dettato_basic_pitch_ensemble_validation() -> None:
    # Dettato notes: 1 agreed strong note, 1 weak unsupported ghost note (vel=38), 1 strong note (vel=82)
    dettato_notes = [
        NoteEvent(pitch=64, start=0.20, end=0.60, velocity=90),
        NoteEvent(pitch=76, start=0.80, end=0.95, velocity=38),
        NoteEvent(pitch=52, start=1.20, end=1.60, velocity=82),
    ]
    bp_notes = [
        NoteEvent(pitch=64, start=0.22, end=0.58, velocity=85),
    ]
    pitch_map = np.zeros((200, 88), dtype=np.float32)
    # No ONNX support -> safe passthrough
    pass_notes, pass_stats = cross_validate_guitar_notes(dettato_notes, bp_notes=None, pitch_map=None)
    assert len(pass_notes) == 3
    assert pass_stats["removed_ghosts"] == 0

    validated, stats = cross_validate_guitar_notes(
        dettato_notes=dettato_notes,
        bp_notes=bp_notes,
        pitch_map=pitch_map,
        frame_hop_sec=0.0116,
    )
    assert stats["confirmed"] == 1
    assert stats["removed_ghosts"] == 1
    assert [n.pitch for n in validated] == [64, 52]
    assert validated[0].velocity >= 90


def test_default_separation_engine_by_device(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert resolve_default_separation_engine("cuda") == "htdemucs_6s"
    assert resolve_default_separation_engine("mps") == "htdemucs_6s"
    assert resolve_default_separation_engine("cpu") == "htdemucs_6s"

    from fastapi.testclient import TestClient

    monkeypatch.setattr("app.api.system.resolve_torch_device", lambda: "mps")
    settings = Settings(tmp_dir=tmp_path / "hw_tmp")
    settings.ensure_dirs()
    app = create_app(settings)
    with TestClient(app) as client:
        resp = client.get("/api/system/hardware")
        assert resp.status_code == 200
        assert resp.json()["default_separation_engine"] == "htdemucs_6s"


def test_midi_pipeline_reports_granular_progress_and_pauses_in_postprocessing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LAMINA_FORCE_DSP_MIDI", "1")
    sr = 22050
    dur = 1.0
    t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
    tone = (0.35 * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)
    stems_dir = tmp_path / "prog_stems"
    stem_paths = {}
    for name in STEM_NAMES:
        p = stems_dir / f"{name}.wav"
        _write_wav(p, tone if name in ("guitar", "bass") else np.zeros_like(t), sr=sr)
        stem_paths[name] = p

    events: list[tuple[float, str]] = []
    run_midi_transcription_pipeline(
        sha256="c" * 64,
        stem_paths=stem_paths,  # type: ignore[arg-type]
        midi_dir=tmp_path / "midi_prog",
        options=MidiCleanOptions(midi_engine="basic_pitch", multi_guitar_split=False),
        bpm=120.0,
        key_tonic="C",
        key_mode="major",
        key_label="C major",
        ffmpeg_bin=resolve_ffmpeg_bin(),
        on_progress=lambda pct, stage: events.append((float(pct), str(stage))),
    )
    pcts = [pct for pct, _st in events]
    stages = [st for _pct, st in events]
    assert "cleaning_midi" in stages
    assert "building_multitrack" in stages
    assert pcts[-1] >= 99.0
    # Ensure monotonically non-decreasing progress across pipeline
    assert all(b >= a for a, b in zip(pcts, pcts[1:]))

    # Now verify pause.flag during cleaning_midi raises JobPausedException immediately
    pause_flag = tmp_path / "pause.flag"

    def _trigger_pause_at_clean(pct: float, stage: str) -> None:
        if stage == "cleaning_midi":
            pause_flag.write_text("pause\n", encoding="utf-8")

    with pytest.raises(JobPausedException):
        run_midi_transcription_pipeline(
            sha256="c" * 64,
            stem_paths=stem_paths,  # type: ignore[arg-type]
            midi_dir=tmp_path / "midi_pause_clean",
            options=MidiCleanOptions(midi_engine="basic_pitch", multi_guitar_split=False),
            bpm=120.0,
            key_tonic="C",
            key_mode="major",
            key_label="C major",
            ffmpeg_bin=resolve_ffmpeg_bin(),
            on_progress=_trigger_pause_at_clean,
            pause_flag_path=pause_flag,
        )


def test_cancel_job_terminates_blocked_worker_immediately(tmp_settings: Settings) -> None:
    cache = CacheManager(tmp_settings.cache_dir)
    wav_path = tmp_settings.uploads_dir / "cancel_slow.wav"
    _write_wav(wav_path, np.zeros(22050, dtype=np.float32), sr=22050)
    sha256 = compute_sha256_file(wav_path)
    meta = probe_audio_metadata(wav_path)
    cache.save_upload(sha256, wav_path, ".wav", "cancel_slow.wav", meta)

    manager = JobManager(
        cache=cache,
        jobs_dir=tmp_settings.jobs_dir,
        ffprobe_bin=tmp_settings.ffprobe_bin,
        max_duration_seconds=tmp_settings.max_duration_seconds,
    )
    try:
        job = manager.submit_job(
            sha256=sha256,
            job_type="echo_check",
            force=True,
            options={"sleep_seconds": 15.0},
        )
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            cur = manager.get_job(job.job_id)
            if cur is not None and cur.status == "running":
                break
            time.sleep(0.05)

        t0 = time.monotonic()
        cancelled = manager.cancel_job(job.job_id)
        elapsed = time.monotonic() - t0
        assert elapsed < 2.0
        assert cancelled.status == "failed"
        assert cancelled.stage == "cancelled"
        assert job.job_id not in manager._processes
    finally:
        manager.shutdown()


def test_guitar_ensemble_macos_cpu_provider_and_timeout_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    assert select_onnx_providers() == ["CPUExecutionProvider"]

    monkeypatch.setattr(sys, "platform", "win32")
    fake_ort = types.SimpleNamespace(
        get_available_providers=lambda: ["CUDAExecutionProvider", "CPUExecutionProvider"]
    )
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)
    assert select_onnx_providers() == ["CUDAExecutionProvider", "CPUExecutionProvider"]

    # Create dummy audio + dummy onnx path, then force timeout/failure -> Dettato notes survive cleanly
    sr = 16000
    dummy_wav = tmp_path / "dummy.wav"
    _write_wav(dummy_wav, 0.2 * np.ones(sr, dtype=np.float32), sr=sr)
    dummy_onnx = tmp_path / "nmp.onnx"
    dummy_onnx.write_bytes(b"not-a-real-onnx")
    monkeypatch.setenv("LAMINA_FORCE_DSP_MIDI", "0")

    notes = [NoteEvent(pitch=64, start=0.1, end=0.5, velocity=95)]
    kept, stats = ensemble_validate_guitar_notes(
        notes=notes,
        audio_path=dummy_wav,
        onnx_model_path=dummy_onnx,
        ffmpeg_bin=resolve_ffmpeg_bin(),
        timeout_seconds=0.0,
    )
    assert len(kept) == 1
    assert kept[0].pitch == 64
    assert stats["removed_ghosts"] == 0

    with pytest.raises(JobPausedException):
        ensemble_validate_guitar_notes(
            notes=notes,
            audio_path=dummy_wav,
            onnx_model_path=dummy_onnx,
            ffmpeg_bin=resolve_ffmpeg_bin(),
            should_pause=lambda: True,
        )


def test_bs_roformer_sw_emits_progress_and_injects_ffmpeg_path(
    sample_wav_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_bin_dir = tmp_path / "fake_ffmpeg_bin"
    fake_bin_dir.mkdir(parents=True)
    fake_ffmpeg = fake_bin_dir / "ffmpeg"
    fake_ffmpeg.write_text("#!/bin/sh\n", encoding="utf-8")

    monkeypatch.setattr(
        "app.services.separation.bs_roformer_sw_engine.resolve_ffmpeg_bin",
        lambda _cfg="ffmpeg": str(fake_ffmpeg),
    )
    monkeypatch.setattr(
        "app.services.separation.bs_roformer_sw_engine.decode_audio_stereo_f32",
        lambda *_args, **_kwargs: np.zeros((2, 2205), dtype=np.float32),
    )
    monkeypatch.setattr(importlib.util, "find_spec", lambda _name: object())

    class _FakeSeparator:
        def __init__(self, output_dir: str, **_kwargs):
            self.out_dir = Path(output_dir)

        def load_model(self, model_filename: str):
            self.model_filename = model_filename

        def separate(self, _audio_path: str):
            out = []
            for stem in STEM_NAMES:
                p = self.out_dir / f"track_({stem}).wav"
                p.write_bytes(sample_wav_path.read_bytes())
                out.append(str(p))
            return out

    monkeypatch.setitem(
        sys.modules,
        "audio_separator",
        types.ModuleType("audio_separator"),
    )
    sep_mod = types.ModuleType("audio_separator.separator")
    sep_mod.Separator = _FakeSeparator  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "audio_separator.separator", sep_mod)

    progress_events: list[tuple[float, str]] = []
    engine = BsRoformerSwEngine()
    stems = engine.separate(
        sample_wav_path,
        tmp_path / "bs_mock_out",
        on_progress=lambda pct, stage: progress_events.append((pct, stage)),
    )
    assert engine.fallback_used is False
    assert set(stems.keys()) == set(STEM_NAMES)
    stages = {st for _p, st in progress_events}
    assert "downloading_model" in stages or "loading_model" in stages
    assert "separating_stems" in stages
    assert "writing_stems" in stages
    assert os.environ.get("PATH", "").split(os.pathsep)[0] == str(fake_bin_dir)


def test_3layer_guitar_archetypes_atomic_chords_and_alphatex_toggle(
    tmp_path: Path,
) -> None:
    from fastapi.testclient import TestClient

    sr = 44100
    dur = 2.6
    t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)

    def _make_stems(sub: str, guitar_stereo: np.ndarray) -> dict[str, Path]:
        d = tmp_path / sub
        paths: dict[str, Path] = {}
        for k in STEM_NAMES:
            p = d / f"{k}.wav"
            _write_wav(
                p,
                guitar_stereo if k == "guitar" else np.zeros((2, t.size), dtype=np.float32),
                sr=sr,
            )
            paths[k] = p
        return paths

    # 1) Type B: Panned twin playing octave-apart notes (110 Hz L vs 220 Hz R) -> full-pitch CQT splits them
    type_b_wav = np.stack(
        [
            0.35 * np.sin(2.0 * np.pi * 110.0 * t),
            0.35 * np.sin(2.0 * np.pi * 220.0 * t),
        ],
        axis=0,
    ).astype(np.float32)
    rep_b = analyze_instrument_presence(
        _make_stems("type_b_oct", type_b_wav), ffmpeg_bin=resolve_ffmpeg_bin()
    )
    assert rep_b.guitar_mix_archetype == "panned_twin"
    assert rep_b.guitar_count == 2
    assert rep_b.guitar_lr_fullpitch_corr < 0.78

    # 2) Type C: Wide double-tracked L/R low rhythm (18ms delayed take) + center high-mid solo (>= 400Hz)
    rng = np.random.default_rng(7)
    rhy_wave = (
        0.28 * np.sin(2.0 * np.pi * 146.83 * t)
        + 0.20 * np.sin(2.0 * np.pi * 220.0 * t)
    ).astype(np.float32)
    delay_samples = int(0.018 * sr)
    rhy_r_wave = np.roll(rhy_wave, delay_samples) * 0.92 + 0.01 * rng.standard_normal(t.size).astype(np.float32)
    solo_env = ((t >= 0.3) & (t <= 2.3)).astype(np.float32)
    center_solo = (0.36 * solo_env * np.sin(2.0 * np.pi * 880.0 * t)).astype(np.float32)

    type_c_paths = _make_stems(
        "type_c_ms",
        np.stack([rhy_wave + center_solo, rhy_r_wave + center_solo], axis=0).astype(np.float32),
    )
    rep_c = analyze_instrument_presence(type_c_paths, ffmpeg_bin=resolve_ffmpeg_bin())
    assert rep_c.guitar_mix_archetype == "wide_rhythm_center_lead"
    assert rep_c.guitar_count == 2
    assert rep_c.guitar_mid_lead_excess >= 0.25

    split_c = split_stereo_guitar_audio(
        type_c_paths["guitar"],
        tmp_path / "type_c_ms",
        ffmpeg_bin=resolve_ffmpeg_bin(),
        guitar_count=rep_c.guitar_count,
    )
    assert split_c.is_stereo_split is True
    assert split_c.archetype == "wide_rhythm_center_lead"
    assert split_c.guitar_left_path is not None and split_c.guitar_right_path is not None
    assert _band_energy(split_c.guitar_left_path, 820.0, 940.0, 0.5, 2.1) > (
        _band_energy(split_c.guitar_right_path, 820.0, 940.0, 0.5, 2.1) * 4.0
    )

    # 3) Layer-2: Sustaining power chord [40, 47] stays intact in rhythm while +6st independent onset solo [53] -> lead
    layer2_notes = [
        NoteEvent(pitch=40, start=0.0, end=1.0, velocity=95),
        NoteEvent(pitch=47, start=0.015, end=1.0, velocity=92),
        NoteEvent(pitch=53, start=0.25, end=0.75, velocity=105),
    ]
    l2_lead, l2_rhythm, l2_meta = split_guitar_notes(layer2_notes, bpm=120.0)
    assert [n.pitch for n in l2_lead] == [53]
    assert {n.pitch for n in l2_rhythm} == {40, 47}
    assert l2_meta["coexistence_ratio"] >= 0.10

    # 4) Layer-3: GET /api/midi/{job_id}/alphatex dynamically merges split tracks & splits single track
    settings = Settings(tmp_dir=tmp_path / "api_cache", max_concurrent_jobs=1)
    settings.ensure_dirs()
    app = create_app(settings)
    with TestClient(app) as client:
        from app.schemas import AudioMetadata, JobRecord

        cache = CacheManager(settings.cache_dir)
        sha = "c" * 64
        src_wav = tmp_path / "toggle.wav"
        _write_wav(src_wav, np.zeros((2, 4410), dtype=np.float32), sr=sr)
        cache.save_upload(
            sha,
            src_wav,
            ".wav",
            "toggle.wav",
            AudioMetadata(
                format="wav",
                duration_seconds=4.0,
                sample_rate=sr,
                channels=2,
                file_size_bytes=src_wav.stat().st_size,
                extractor="soundfile",
                probe_ms=1.0,
            ),
        )

        split_job_id = "job_split_1"
        notes_split_path = cache.get_midi_notes_json_path(sha, "opt1")
        notes_split_path.parent.mkdir(parents=True, exist_ok=True)
        notes_split_path.write_text(
            '{"sha256": "' + sha + '", "options_hash": "opt1", "bpm": 120.0, "tracks": {'
            '"guitar_lead": [{"pitch": 76, "start": 0.0, "end": 0.5, "velocity": 100}],'
            '"guitar_rhythm": [{"pitch": 40, "start": 0.0, "end": 0.5, "velocity": 95}]'
            "}}",
            encoding="utf-8",
        )
        now = time.time()
        app.state.job_manager._jobs[split_job_id] = JobRecord(
            job_id=split_job_id,
            sha256=sha,
            job_type="transcribe_midi",
            status="succeeded",
            progress=100.0,
            stage="completed",
            created_at=now,
            updated_at=now,
            result={
                "sha256": sha,
                "options_hash": "opt1",
                "bpm": 120.0,
                "notes_json_path": str(notes_split_path),
            },
        )
        merged_resp = client.get(f"/api/midi/{split_job_id}/alphatex?track=guitar")
        assert merged_resp.status_code == 200
        assert merged_resp.json()["note_count"] == 2

        single_job_id = "job_single_1"
        notes_single_path = cache.get_midi_notes_json_path(sha, "opt2")
        notes_single_path.parent.mkdir(parents=True, exist_ok=True)
        notes_single_path.write_text(
            '{"sha256": "' + sha + '", "options_hash": "opt2", "bpm": 120.0, "tracks": {'
            '"guitar": ['
            '{"pitch": 40, "start": 0.0, "end": 0.8, "velocity": 95},'
            '{"pitch": 47, "start": 0.01, "end": 0.8, "velocity": 92},'
            '{"pitch": 53, "start": 0.25, "end": 0.75, "velocity": 105}'
            "]}}",
            encoding="utf-8",
        )
        app.state.job_manager._jobs[single_job_id] = JobRecord(
            job_id=single_job_id,
            sha256=sha,
            job_type="transcribe_midi",
            status="succeeded",
            progress=100.0,
            stage="completed",
            created_at=now,
            updated_at=now,
            result={
                "sha256": sha,
                "options_hash": "opt2",
                "bpm": 120.0,
                "notes_json_path": str(notes_single_path),
            },
        )
        lead_resp = client.get(f"/api/midi/{single_job_id}/alphatex?track=guitar_lead")
        rhy_resp = client.get(f"/api/midi/{single_job_id}/alphatex?track=guitar_rhythm")
        assert lead_resp.status_code == 200 and lead_resp.json()["note_count"] == 1
        assert rhy_resp.status_code == 200 and rhy_resp.json()["note_count"] == 2
