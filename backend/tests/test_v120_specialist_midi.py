from __future__ import annotations

import builtins
import importlib.util
import sys
import types
import wave
from pathlib import Path

import numpy as np
import pretty_midi
import pytest

from app.config import resolve_ffmpeg_bin
from app.schemas import MidiCleanOptions, STEM_NAMES
from app.services import midi as midi_pkg
from app.services import music_analysis
from app.services.midi import run_midi_transcription_pipeline
from app.services.midi.alphatex_builder import build_alphatex
from app.services.midi.clean_guitar_transcriber import (
    resolve_hf_midi_cache_dir,
    transcribe_clean_guitar_hf,
)
from app.services.midi.cleaner import clean_notes
from app.services.midi.fcpe_transcriber import (
    FCPE_HOP_SEC,
    FCPE_SR,
    correct_guitar_solo_with_fcpe,
    segment_f0_to_monophonic_notes,
)
from app.services.midi.guitar_chord_prior import rescore_guitar_chords
from app.services.midi.types import NoteEvent


def _write_wav(path: Path, samples: np.ndarray, sr: int = 16000) -> None:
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


# 1. Beat This! downbeat refinement + quantize/AlphaTex bar alignment + fallback
def test_beat_this_downbeats_align_cleaner_and_alphatex_and_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sr = 22050
    dur = 6.0
    t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
    drums = np.zeros_like(t)
    for beat_idx in range(12):
        tb = 0.30 + beat_idx * 0.50
        mask = (t >= tb) & (t < tb + 0.08)
        drums[mask] = 0.6 * np.sin(2.0 * np.pi * 90.0 * (t[mask] - tb))
    bass = (0.3 * np.sin(2.0 * np.pi * 110.0 * t)).astype(np.float32)
    guitar = (0.25 * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)

    stems = {
        "drums": tmp_path / "drums.wav",
        "bass": tmp_path / "bass.wav",
        "guitar": tmp_path / "guitar.wav",
    }
    for k, sig in (("drums", drums), ("bass", bass), ("guitar", guitar)):
        _write_wav(stems[k], sig, sr=sr)

    # Fake beat_this returning exact 0.30s downbeat-shifted 120 BPM grid
    fake_beats = [0.30 + i * 0.50 for i in range(12)]
    fake_downbeats = [0.30, 2.30, 4.30]
    monkeypatch.setattr(
        music_analysis,
        "_track_beats_with_beat_this",
        lambda _y, _sr: (fake_beats, fake_downbeats),
    )
    res_bt = music_analysis.refine_music_analysis_from_stems(
        stems, ffmpeg_bin=resolve_ffmpeg_bin()
    )
    assert res_bt.bpm == pytest.approx(120.0, abs=1.5)
    assert res_bt.downbeat_times == [0.3, 2.3, 4.3]
    assert res_bt.downbeat_offset == pytest.approx(0.3, abs=0.01)

    # Note quantized with downbeat_times aligns cleanly to 0.30s bar boundary in cleaner & AlphaTex
    raw_notes = [
        NoteEvent(pitch=45, start=0.31, end=0.79, velocity=95),
        NoteEvent(pitch=52, start=2.29, end=2.79, velocity=95),
    ]
    cleaned, _stats = clean_notes(
        notes=raw_notes,
        bpm=120.0,
        key_tonic="A",
        key_mode="minor",
        quantize="1/16",
        track_name="guitar",
        beat_times=res_bt.beat_times,
        downbeat_times=res_bt.downbeat_times,
        downbeat_offset=res_bt.downbeat_offset,
    )
    assert cleaned[0].start == pytest.approx(0.3, abs=0.01)
    assert cleaned[1].start == pytest.approx(2.3, abs=0.01)

    built = build_alphatex(
        notes=cleaned,
        track_name="guitar",
        bpm=120.0,
        downbeat_times=res_bt.downbeat_times,
    )
    assert built["bars"][0]["start_sec"] == pytest.approx(0.3, abs=0.01)
    assert built["bars"][1]["start_sec"] == pytest.approx(2.3, abs=0.01)
    assert "\\tempo 120" in built["alphatex"]

    # Fallback: if beat_this import/runtime fails, librosa still produces valid downbeats
    real_import = builtins.__import__

    def _fail_beat_this(name, *args, **kwargs):
        if name.startswith("beat_this"):
            raise ImportError("beat_this missing")
        return real_import(name, *args, **kwargs)

    monkeypatch.undo()
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object() if name == "beat_this" else None)
    monkeypatch.setattr(builtins, "__import__", _fail_beat_this)
    assert music_analysis._track_beats_with_beat_this(drums, sr) is None

    res_fb = music_analysis.refine_music_analysis_from_stems(
        stems, ffmpeg_bin=resolve_ffmpeg_bin()
    )
    assert res_fb.bpm > 0.0
    assert len(res_fb.beat_times) >= 2
    assert len(res_fb.downbeat_times) >= 1


# 2. TorchFCPE monophonic segmentation + solo F0 cross-correction + fallback
def test_torchfcpe_monophonic_segmentation_and_solo_correction_and_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sr = FCPE_SR
    dur = 2.0
    y = np.zeros(int(dur * sr), dtype=np.float32)
    t = np.linspace(0.0, dur, y.size, endpoint=False, dtype=np.float32)
    # Note 1: A4 (440 Hz -> MIDI 69) in [0.10, 0.70] with slight vibrato
    # Tiny 20ms blip in [0.80, 0.82] (<60ms) -> must be dropped
    # Note 2: E4 (329.63 Hz -> MIDI 64) in [1.00, 1.60]
    m1 = (t >= 0.10) & (t < 0.70)
    m_blip = (t >= 0.80) & (t < 0.82)
    m2 = (t >= 1.00) & (t < 1.60)
    y[m1] = 0.35 * np.sin(2.0 * np.pi * 440.0 * t[m1])
    y[m_blip] = 0.30 * np.sin(2.0 * np.pi * 523.25 * t[m_blip])
    y[m2] = 0.35 * np.sin(2.0 * np.pi * 329.63 * t[m2])

    n_frames = int(dur / FCPE_HOP_SEC)
    f0 = np.zeros(n_frames, dtype=np.float32)
    # Subtle +-12 cents vibrato wobble around A4=440Hz should still yield 1 held note (69)
    for i in range(10, 70):
        f0[i] = float(440.0 * (2.0 ** (0.12 * np.sin(i * 0.6) / 12.0)))
    for i in range(80, 82):
        f0[i] = 523.25
    for i in range(100, 160):
        f0[i] = 329.63

    mono_notes = segment_f0_to_monophonic_notes(
        f0_hz=f0, audio_16k=y, sr=sr, hop_sec=FCPE_HOP_SEC, min_duration_ms=60.0
    )
    assert [n.pitch for n in mono_notes] == [69, 64]
    # Zero simultaneous overlap ("zero ghost chords")
    assert mono_notes[0].end <= mono_notes[1].start

    # Solo F0 cross-correction fixes isolated semitone/octave Dettato solo note, preserves chord intact
    raw_lead = [
        NoteEvent(pitch=40, start=0.0, end=0.5, velocity=95),   # Chord pair (must NOT change)
        NoteEvent(pitch=47, start=0.01, end=0.5, velocity=92),
        NoteEvent(pitch=70, start=0.60, end=1.00, velocity=90),  # +1 semitone off (F0=69 / 440Hz)
        NoteEvent(pitch=76, start=1.10, end=1.50, velocity=90),  # +12 octave high (F0=64 / 329.63Hz)
    ]
    f0_lead = np.zeros(200, dtype=np.float32)
    f0_lead[60:100] = 440.0
    f0_lead[110:150] = 329.63
    fixed_lead, fix_count = correct_guitar_solo_with_fcpe(
        raw_lead, f0_lead, hop_sec=FCPE_HOP_SEC
    )
    assert fix_count == 2
    assert fixed_lead[0].pitch == 40 and fixed_lead[1].pitch == 47
    assert fixed_lead[2].pitch == 69
    assert fixed_lead[3].pitch == 64

    # Fallback: if TorchFCPE raises during vocals transcription, Dettato fallback still succeeds
    monkeypatch.setenv("LAMINA_FORCE_DSP_MIDI", "0")
    stems = {}
    for s in STEM_NAMES:
        p = tmp_path / "fcpe_fb" / f"{s}.wav"
        _write_wav(p, y if s == "vocals" else np.zeros_like(y), sr=sr)
        stems[s] = p

    class FakeDettato:
        def load_models(self):
            return None

        def close(self):
            return None

        def transcribe_array(self, y_arr, sr, stem_name, **kwargs):
            return [NoteEvent(pitch=69, start=0.1, end=0.6, velocity=90)], "dettato_cpu", "Dettato fallback"

    monkeypatch.setattr(midi_pkg, "is_fcpe_available", lambda: True)
    monkeypatch.setattr(midi_pkg, "is_hf_midi_available", lambda: False)
    monkeypatch.setattr(midi_pkg, "is_dettato_available", lambda: True)
    monkeypatch.setattr(midi_pkg, "DettatoPitchedTranscriber", FakeDettato)
    monkeypatch.setattr(
        midi_pkg,
        "transcribe_monophonic_fcpe",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("fcpe crash")),
    )

    res = run_midi_transcription_pipeline(
        sha256="d" * 64,
        stem_paths=stems,  # type: ignore[arg-type]
        midi_dir=tmp_path / "midi_fcpe_fb",
        options=MidiCleanOptions(midi_engine="dettato", multi_guitar_split=False),
        bpm=120.0,
        key_tonic="C",
        key_mode="major",
        key_label="C major",
        ffmpeg_bin=resolve_ffmpeg_bin(),
        instrument_presence={
            "stems": {
                s: {"present": s == "vocals", "relative_db": -5.0 if s == "vocals" else -80.0, "active_ratio": 0.5 if s == "vocals" else 0.0}
                for s in STEM_NAMES
            },
            "guitar_count": 0,
            "skipped_midi_stems": [s for s in STEM_NAMES if s != "vocals"],
        },
    )
    assert res["backend"] == "dettato_cpu"
    assert any(tr["track"] == "vocals" and tr["note_count"] == 1 for tr in res["tracks"])


# 3. Tone routing: clean_acoustic -> hf-midi-transcription, distorted_electric -> Dettato + fallback
def test_clean_vs_distorted_guitar_specialist_routing_and_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sr = 16000
    t = np.linspace(0.0, 1.5, int(1.5 * sr), endpoint=False, dtype=np.float32)
    clean_wav = tmp_path / "clean_guitar.wav"
    _write_wav(clean_wav, 0.35 * np.sin(2.0 * np.pi * 330.0 * t), sr=sr)

    raw_dist = 1.8 * np.sin(2.0 * np.pi * 110.0 * t) + 1.2 * np.sin(2.0 * np.pi * 165.0 * t)
    distorted_wav = tmp_path / "dist_guitar.wav"
    _write_wav(distorted_wav, np.tanh(3.5 * raw_dist).astype(np.float32), sr=sr)

    monkeypatch.setenv("LAMINA_TMP_DIR", str(tmp_path / "app_tmp"))
    monkeypatch.setenv("LAMINA_FORCE_DSP_MIDI", "0")

    hf_calls: list[str] = []
    captured_cache_dirs: list[str] = []

    class FakeHfModel:
        @classmethod
        def from_pretrained(cls, repo_id: str, instrument: str = "guitar", cache_dir: str | None = None, **_kw):
            captured_cache_dirs.append(str(cache_dir or ""))
            hf_calls.append(f"{repo_id}:{instrument}")
            return cls()

        def transcribe(self, _audio_path: str, out_mid_path: str, **_kw):
            pm = pretty_midi.PrettyMIDI()
            inst = pretty_midi.Instrument(program=24)
            inst.notes.append(pretty_midi.Note(velocity=96, pitch=64, start=0.1, end=0.8))
            pm.instruments.append(inst)
            pm.write(out_mid_path)

    fake_hf_mod = types.ModuleType("hf_midi_transcription")
    fake_hf_mod.MidiTranscriptionModel = FakeHfModel  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "hf_midi_transcription", fake_hf_mod)

    # Verify cache resolution + fake inference directly
    assert str(resolve_hf_midi_cache_dir()).startswith(str(tmp_path / "app_tmp"))
    hf_notes, hf_back, _hf_det = transcribe_clean_guitar_hf(
        clean_wav, ffmpeg_bin=resolve_ffmpeg_bin()
    )
    assert [n.pitch for n in hf_notes] == [64]
    assert hf_back in ("hf_guitar_cuda", "hf_guitar_mps", "hf_guitar_cpu")
    assert hf_calls == ["xavriley/midi-transcription-models:guitar"]
    assert captured_cache_dirs and str(tmp_path / "app_tmp") in captured_cache_dirs[0]

    # Pipeline routing test
    dettato_guitar_calls: list[str] = []

    class FakeDettatoGuitar:
        def load_models(self):
            return None

        def close(self):
            return None

        def transcribe_array(self, y_arr, sr, stem_name, **kwargs):
            dettato_guitar_calls.append(stem_name)
            return [NoteEvent(pitch=40, start=0.1, end=0.7, velocity=95)], "dettato_cpu", "Dettato distorted"

    monkeypatch.setattr(midi_pkg, "is_hf_midi_available", lambda: True)
    monkeypatch.setattr(midi_pkg, "is_fcpe_available", lambda: False)
    monkeypatch.setattr(midi_pkg, "is_dettato_available", lambda: True)
    monkeypatch.setattr(midi_pkg, "DettatoPitchedTranscriber", FakeDettatoGuitar)

    def _run_for_guitar(wav_path: Path, sub: str) -> dict:
        stems = {}
        for s in STEM_NAMES:
            p = tmp_path / sub / f"{s}.wav"
            _write_wav(
                p,
                np.zeros_like(t),
                sr=sr,
            )
            stems[s] = p
        stems["guitar"] = wav_path
        return run_midi_transcription_pipeline(
            sha256="e" * 64,
            stem_paths=stems,  # type: ignore[arg-type]
            midi_dir=tmp_path / f"midi_{sub}",
            options=MidiCleanOptions(midi_engine="dettato", multi_guitar_split=False),
            bpm=120.0,
            key_tonic="C",
            key_mode="major",
            key_label="C major",
            ffmpeg_bin=resolve_ffmpeg_bin(),
            instrument_presence={
                "stems": {
                    s: {"present": s == "guitar", "relative_db": -5.0 if s == "guitar" else -80.0, "active_ratio": 0.5 if s == "guitar" else 0.0}
                    for s in STEM_NAMES
                },
                "guitar_count": 1,
                "skipped_midi_stems": [s for s in STEM_NAMES if s != "guitar"],
            },
        )

    # Clean acoustic -> routed to hf-midi-transcription
    res_clean = _run_for_guitar(clean_wav, "clean_run")
    assert res_clean["guitar_tone"] == "clean_acoustic"
    assert res_clean["backend"].startswith("hf_guitar_")
    assert len(dettato_guitar_calls) == 0

    # Distorted electric -> stays on Dettato pipeline
    res_dist = _run_for_guitar(distorted_wav, "dist_run")
    assert res_dist["guitar_tone"] == "distorted_electric"
    assert res_dist["backend"] == "dettato_cpu"
    assert dettato_guitar_calls == ["guitar"]

    # Fallback when hf-midi-transcription raises -> Dettato safely runs on clean_acoustic too
    monkeypatch.setattr(
        midi_pkg,
        "transcribe_clean_guitar_hf",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("hf offline")),
    )
    res_fb = _run_for_guitar(clean_wav, "clean_fb_run")
    assert res_fb["backend"] == "dettato_cpu"


# 4. guitar_chord_prior: fix broken power/barre chords, preserve intentional maj7/sus4/add9 tensions
def test_guitar_chord_prior_fixes_bleed_and_preserves_tensions() -> None:
    # 1) Broken E5 power chord with weak 1-semitone-flat tritone error (46 -> 47)
    broken_power = [
        NoteEvent(pitch=40, start=0.0, end=0.8, velocity=105),  # E2
        NoteEvent(pitch=46, start=0.01, end=0.8, velocity=52),  # Bb2 weak borderline (off by -1 from B2=47)
        NoteEvent(pitch=52, start=0.02, end=0.8, velocity=98),  # E3
    ]
    fixed_power, st1 = rescore_guitar_chords(broken_power)
    assert [n.pitch for n in fixed_power] == [40, 47, 52]
    assert st1["corrected"] == 1

    # 2) Full 6-string E-major barre chord with weak wrong 4th string/octave 60->59 & adjacent bleed 41 removed
    barre_with_bleed = [
        NoteEvent(pitch=40, start=1.0, end=1.8, velocity=106),  # E2
        NoteEvent(pitch=41, start=1.01, end=1.8, velocity=44),  # F2 adjacent bleed duplicate (removed)
        NoteEvent(pitch=47, start=1.01, end=1.8, velocity=98),  # B2
        NoteEvent(pitch=52, start=1.02, end=1.8, velocity=95),  # E3
        NoteEvent(pitch=56, start=1.02, end=1.8, velocity=94),  # G#3
        NoteEvent(pitch=60, start=1.03, end=1.8, velocity=50),  # C4 borderline +1 error (snaps -> B3=59)
        NoteEvent(pitch=64, start=1.03, end=1.8, velocity=92),  # E4
    ]
    fixed_barre, st2 = rescore_guitar_chords(barre_with_bleed)
    assert [n.pitch for n in fixed_barre] == [40, 47, 52, 56, 59, 64]
    assert st2["removed"] == 1
    assert st2["corrected"] == 1

    # 3) Intentional tensions (Cmaj7, Dsus4, Cadd9) with sufficient velocity -> 100% preserved
    cmaj7 = [
        NoteEvent(pitch=48, start=2.0, end=2.8, velocity=92),
        NoteEvent(pitch=52, start=2.01, end=2.8, velocity=90),
        NoteEvent(pitch=55, start=2.01, end=2.8, velocity=88),
        NoteEvent(pitch=59, start=2.02, end=2.8, velocity=86),
    ]
    dsus4 = [
        NoteEvent(pitch=50, start=3.0, end=3.8, velocity=96),
        NoteEvent(pitch=55, start=3.01, end=3.8, velocity=92),
        NoteEvent(pitch=57, start=3.02, end=3.8, velocity=90),
    ]
    cadd9 = [
        NoteEvent(pitch=48, start=4.0, end=4.8, velocity=95),
        NoteEvent(pitch=52, start=4.01, end=4.8, velocity=92),
        NoteEvent(pitch=55, start=4.01, end=4.8, velocity=88),
        NoteEvent(pitch=62, start=4.02, end=4.8, velocity=85),
    ]
    kept_tensions, st3 = rescore_guitar_chords(cmaj7 + dsus4 + cadd9)
    assert st3 == {"corrected": 0, "removed": 0}
    assert [n.pitch for n in kept_tensions] == [
        48, 52, 55, 59,
        50, 55, 57,
        48, 52, 55, 62,
    ]
