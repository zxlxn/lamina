from __future__ import annotations

import gc

import numpy as np
import pytest

from app.services.midi.dettato_transcriber import (
    DettatoPitchedTranscriber,
    merge_chunk_notes,
)
from app.services.midi.types import NoteEvent


def test_merge_chunk_notes_deduplicates_overlap_boundary() -> None:
    chunk0 = [
        NoteEvent(pitch=64, start=28.50, end=29.90, velocity=90),
        NoteEvent(pitch=60, start=10.00, end=10.40, velocity=80),
    ]
    chunk1 = [
        NoteEvent(pitch=64, start=28.52, end=30.80, velocity=94),
        NoteEvent(pitch=67, start=31.00, end=31.50, velocity=86),
    ]

    merged = merge_chunk_notes([chunk0, chunk1])
    p64 = [n for n in merged if n.pitch == 64]
    assert len(p64) == 1
    assert p64[0].start == pytest.approx(28.50, abs=1e-6)
    assert p64[0].end == pytest.approx(30.80, abs=1e-6)
    assert p64[0].velocity == 94
    assert {n.pitch for n in merged} == {60, 64, 67}


def test_dettato_30s_chunking_stage1_stage2_only_and_gc(monkeypatch) -> None:
    run_calls: list[dict] = []
    repair_calls: list[int] = []
    gc_calls: list[int] = []

    class FakeTranscriber:
        def run(self, audio, **kwargs):
            run_calls.append({"len": len(audio), "kwargs": kwargs})
            maps = {"onset": np.zeros((10, 88), dtype=np.float32)}
            bufs = {"hidden": "fake_hidden_tensor"}
            return maps, bufs

    class FakeRepairer:
        def from_run(self, transcriber, maps, hidden):
            assert hidden == "fake_hidden_tensor"
            idx = len(repair_calls)
            repair_calls.append(idx)
            if idx == 0:
                # Boundary note inside 28..30s overlap + out-of-range low note (pitch 24)
                return (
                    {
                        "onset": np.array([1.0, 28.50], dtype=np.float64),
                        "offset": np.array([1.5, 29.85], dtype=np.float64),
                        "pitch": np.array([24, 64], dtype=np.int64),
                        "inserted": np.array([False, False], dtype=bool),
                        "score": np.array([0.9, 0.92], dtype=np.float32),
                    },
                    {},
                    {"transcribed": 2, "kept": 2, "inserted": 0, "dropped": 0},
                )
            if idx == 1:
                # Continuing note at chunk 1 local t=0.52s -> global 28.52s
                return (
                    {
                        "onset": np.array([0.52], dtype=np.float64),
                        "offset": np.array([2.40], dtype=np.float64),
                        "pitch": np.array([64], dtype=np.int64),
                        "inserted": np.array([False], dtype=bool),
                        "score": np.array([0.95], dtype=np.float32),
                    },
                    {},
                    {"transcribed": 1, "kept": 1, "inserted": 0, "dropped": 0},
                )
            return (
                {
                    "onset": np.array([1.0], dtype=np.float64),
                    "offset": np.array([1.4], dtype=np.float64),
                    "pitch": np.array([67], dtype=np.int64),
                    "inserted": np.array([True], dtype=bool),
                    "score": np.array([0.85], dtype=np.float32),
                },
                {},
                {"transcribed": 0, "kept": 0, "inserted": 1, "dropped": 0},
            )

    orig_collect = gc.collect

    def spy_collect():
        gc_calls.append(1)
        return orig_collect()

    monkeypatch.setattr(gc, "collect", spy_collect)

    runner = DettatoPitchedTranscriber(
        device="cpu",
        transcriber=FakeTranscriber(),
        repairer=FakeRepairer(),
        chunk_seconds=30.0,
        overlap_seconds=2.0,
    )

    # 65 seconds at 16 kHz -> 3 chunks: [0..30s], [28..58s], [56..65s]
    y_16k = 0.25 * np.ones(65 * 16000, dtype=np.float32)
    progress_events: list[tuple[float, str]] = []

    notes, backend, detail = runner.transcribe_array(
        y_16k,
        sr=16000,
        stem_name="guitar",
        on_progress=lambda pct, stage: progress_events.append((pct, stage)),
        progress_range=(25.0, 40.0),
    )

    assert len(run_calls) == 3
    assert len(repair_calls) == 3
    for call in run_calls:
        # Must skip grouper (sub_hop_frac=None) and capture only hidden tap for Stage 2 evidence
        assert call["kwargs"]["taps"] == ("hidden",)
        assert call["kwargs"]["sub_hop_frac"] is None

    assert backend == "dettato_cpu"
    assert "Stage 1" in detail and "Stage 2" in detail
    assert len(gc_calls) >= 3
    assert len(progress_events) == 3

    # Pitch 24 is below guitar bound (40..88) so filtered out;
    # Pitch 64 across chunk 0 & chunk 1 overlap is stitched into 1 note;
    # Pitch 67 in chunk 2 shifted by +56.0s -> 57.0..57.4s
    pitches = [n.pitch for n in notes]
    assert pitches == [64, 67]
    assert notes[0].start == pytest.approx(28.50, abs=1e-4)
    assert notes[0].end == pytest.approx(30.40, abs=1e-4)
    assert notes[1].start == pytest.approx(57.0, abs=1e-4)


def test_dettato_skips_silent_chunks_and_uses_inference_mode() -> None:
    import torch

    inferred_flags: list[bool] = []
    run_chunks: list[int] = []

    class FakeTranscriber:
        def run(self, audio, **kwargs):
            inferred_flags.append(torch.is_inference_mode_enabled())
            run_chunks.append(len(audio))
            return {"onset": np.zeros((4, 88), dtype=np.float32)}, {"hidden": "h"}

    class FakeRepairer:
        def from_run(self, transcriber, maps, hidden):
            return (
                {
                    "onset": np.array([0.5], dtype=np.float64),
                    "offset": np.array([1.2], dtype=np.float64),
                    "pitch": np.array([64], dtype=np.int64),
                    "score": np.array([0.9], dtype=np.float32),
                },
                {},
                {},
            )

    runner = DettatoPitchedTranscriber(
        device="cpu",
        transcriber=FakeTranscriber(),
        repairer=FakeRepairer(),
        chunk_seconds=30.0,
        overlap_seconds=2.0,
    )

    # 60s track: chunk 0 [0..30s] has ultra-low noise (-65 dBFS, well below -48 dBFS),
    # chunk 1 [28..58s] active in [31..58s], chunk 2 [56..60s] silent too!
    y_16k = np.full(60 * 16000, 0.0005, dtype=np.float32)
    y_16k[31 * 16000 : 50 * 16000] = 0.25

    chunk_events: list[tuple[int, int, str, bool]] = []
    notes, _backend, detail = runner.transcribe_array(
        y_16k,
        sr=16000,
        stem_name="guitar",
        on_chunk_done=lambda idx, total, stage, inferred: chunk_events.append(
            (idx, total, stage, inferred)
        ),
    )

    # Only chunk 1 was active; chunks 0 and 2 were silent (< -48 dBFS) and skipped
    assert len(run_chunks) == 1
    assert inferred_flags == [True]
    assert [ev[3] for ev in chunk_events] == [False, True, False]
    assert len(notes) == 1
    assert "skipped 2 silent" in detail


def test_pipeline_uses_dettato_for_lead_and_fast_basic_pitch_for_other(
    sample_wav_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.schemas import MidiCleanOptions, STEM_NAMES
    from app.services import midi as midi_pkg
    from app.services.midi import run_midi_transcription_pipeline

    dettato_stems: list[str] = []
    fast_stems: list[str] = []

    class FakeDettatoRunner:
        def load_models(self):
            return None

        def close(self):
            return None

        def transcribe_array(self, y_arr, sr, stem_name, **kwargs):
            dettato_stems.append(stem_name)
            on_chunk_done = kwargs.get("on_chunk_done")
            if on_chunk_done:
                on_chunk_done(1, 1, f"transcribing_{stem_name}", True)
            pitch = 40 if stem_name == "bass" else 64
            return [NoteEvent(pitch=pitch, start=0.2, end=0.7, velocity=95)], "dettato_mps", "Dettato HD"

    def fake_transcribe_pitched(audio_path, stem_name, **kwargs):
        fast_stems.append(stem_name)
        return [NoteEvent(pitch=60, start=0.3, end=0.8, velocity=85)], "dsp_fallback", "Fast BP"

    monkeypatch.setenv("LAMINA_FORCE_DSP_MIDI", "0")
    monkeypatch.setattr(midi_pkg, "is_dettato_available", lambda: True)
    monkeypatch.setattr(midi_pkg, "is_fcpe_available", lambda: False)
    monkeypatch.setattr(midi_pkg, "is_hf_midi_available", lambda: False)
    monkeypatch.setattr(midi_pkg, "DettatoPitchedTranscriber", FakeDettatoRunner)
    monkeypatch.setattr(midi_pkg, "transcribe_pitched", fake_transcribe_pitched)

    import soundfile as sf
    stems = {}
    t_arr = np.linspace(0.0, 1.0, 16000, endpoint=False, dtype=np.float32)
    tone = (0.3 * np.sin(2.0 * np.pi * 440.0 * t_arr)).astype(np.float32)
    for stem in STEM_NAMES:
        p = tmp_path / f"{stem}.wav"
        sf.write(str(p), tone, 16000, subtype="PCM_16")
        stems[stem] = p

    unit_events: list[tuple[float, str, int, int]] = []
    res = run_midi_transcription_pipeline(
        sha256="b" * 64,
        stem_paths=stems,
        midi_dir=tmp_path / "midi_out",
        options=MidiCleanOptions(midi_engine="dettato", multi_guitar_split=False),
        bpm=120.0,
        key_tonic="C",
        key_mode="major",
        key_label="C major",
        on_unit_progress=lambda pct, st, done, tot, _post=4.0: unit_events.append((pct, st, done, tot)),
    )

    assert dettato_stems == ["vocals", "guitar", "bass", "piano"]
    assert fast_stems == ["other"]
    assert res["backend"] == "dettato_mps"
    assert len(unit_events) >= 2
