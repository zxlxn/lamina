from __future__ import annotations

import importlib.util
import inspect
import logging
import os
import tempfile
from pathlib import Path
from typing import Any

import pretty_midi

from app.config import configure_torch_runtime, resolve_ffmpeg_bin, resolve_torch_device
from app.schemas import MidiBackendType
from app.services.midi.types import NoteEvent
from app.services.separation.base import cleanup_memory

logger = logging.getLogger(__name__)

DEFAULT_HF_REPO_ID = "xavriley/midi-transcription-models"


def resolve_hf_midi_cache_dir() -> Path:
    cache_dir = Path(os.environ.get("LAMINA_TMP_DIR", "tmp")) / "models" / "hf_midi_transcription"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir


def is_hf_midi_available() -> bool:
    if os.environ.get("LAMINA_FORCE_DSP_MIDI") == "1":
        return False
    return importlib.util.find_spec("hf_midi_transcription") is not None


def _backend_for_device(device: str) -> MidiBackendType:
    if device.startswith("cuda"):
        return "hf_guitar_cuda"
    if device == "mps":
        return "hf_guitar_mps"
    return "hf_guitar_cpu"


def _midi_file_to_notes(
    midi_path: Path,
    pitch_min: int = 40,
    pitch_max: int = 88,
) -> list[NoteEvent]:
    pm = pretty_midi.PrettyMIDI(str(midi_path))
    notes: list[NoteEvent] = []
    for inst in pm.instruments:
        if inst.is_drum:
            continue
        for n in inst.notes:
            p = int(n.pitch)
            if p < pitch_min or p > pitch_max:
                continue
            s = max(0.0, float(n.start))
            e = float(n.end)
            if e <= s + 0.015:
                continue
            notes.append(
                NoteEvent(
                    pitch=p,
                    start=round(s, 4),
                    end=round(e, 4),
                    velocity=max(1, min(127, int(n.velocity))),
                )
            )
    notes.sort(key=lambda item: (item.start, item.pitch))
    return notes


def _filter_kwargs(fn: Any, candidates: dict[str, Any]) -> dict[str, Any]:
    try:
        params = inspect.signature(fn).parameters
        if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
            return candidates
        return {k: v for k, v in candidates.items() if k in params}
    except Exception:
        return {}


def transcribe_clean_guitar_hf(
    audio_path: Path,
    ffmpeg_bin: str = "ffmpeg",
    cache_dir: Path | None = None,
) -> tuple[list[NoteEvent], MidiBackendType, str]:
    """Transcribe clean/acoustic guitar with MIT hf-midi-transcription (guitar-gaps)."""
    resolved_cache = cache_dir or resolve_hf_midi_cache_dir()
    resolved_cache.mkdir(parents=True, exist_ok=True)

    ffmpeg_exec = resolve_ffmpeg_bin(ffmpeg_bin)
    ffmpeg_dir = str(Path(ffmpeg_exec).parent)
    cur_path = os.environ.get("PATH", "")
    if ffmpeg_dir and ffmpeg_dir not in cur_path.split(os.pathsep):
        os.environ["PATH"] = f"{ffmpeg_dir}{os.pathsep}{cur_path}" if cur_path else ffmpeg_dir

    prev_hf_cache = os.environ.get("HF_HUB_CACHE")
    os.environ["HF_HUB_CACHE"] = str(resolved_cache)

    import hf_midi_transcription  # type: ignore[import-not-found]

    device = configure_torch_runtime(resolve_torch_device())
    model = None
    try:
        with tempfile.TemporaryDirectory(dir=resolved_cache) as tmp_dir:
            out_mid = Path(tmp_dir) / "clean_guitar.mid"
            model_cls = getattr(hf_midi_transcription, "MidiTranscriptionModel", None)
            if model_cls is not None:
                load_kwargs = _filter_kwargs(
                    model_cls.from_pretrained,
                    {
                        "instrument": "guitar",
                        "cache_dir": str(resolved_cache),
                        "device": device,
                    },
                )
                try:
                    model = model_cls.from_pretrained(DEFAULT_HF_REPO_ID, **load_kwargs)
                    tr_kwargs = _filter_kwargs(model.transcribe, {"device": device})
                    model.transcribe(str(audio_path), str(out_mid), **tr_kwargs)
                except Exception as exc:
                    if device != "cpu":
                        logger.warning(
                            "hf-midi-transcription failed on %s (%s); retrying CPU",
                            device,
                            exc,
                        )
                        device = configure_torch_runtime("cpu")
                        load_kwargs = _filter_kwargs(
                            model_cls.from_pretrained,
                            {
                                "instrument": "guitar",
                                "cache_dir": str(resolved_cache),
                                "device": device,
                            },
                        )
                        model = model_cls.from_pretrained(DEFAULT_HF_REPO_ID, **load_kwargs)
                        tr_kwargs = _filter_kwargs(model.transcribe, {"device": device})
                        model.transcribe(str(audio_path), str(out_mid), **tr_kwargs)
                    else:
                        raise
            else:
                tr_fn = getattr(hf_midi_transcription, "transcribe_audio", None)
                if tr_fn is None:
                    raise RuntimeError(
                        "hf_midi_transcription exposes neither MidiTranscriptionModel nor transcribe_audio"
                    )
                fn_kwargs = _filter_kwargs(
                    tr_fn,
                    {
                        "audio_path": str(audio_path),
                        "output_midi_path": str(out_mid),
                        "instrument": "guitar",
                        "device": device,
                        "cache_dir": str(resolved_cache),
                    },
                )
                tr_fn(**fn_kwargs)

            notes = _midi_file_to_notes(out_mid, pitch_min=40, pitch_max=88)
        backend = _backend_for_device(device)
        return notes, backend, f"hf-midi-transcription guitar-gaps ({backend})"
    finally:
        if prev_hf_cache is None:
            os.environ.pop("HF_HUB_CACHE", None)
        else:
            os.environ["HF_HUB_CACHE"] = prev_hf_cache
        del model
        cleanup_memory()
