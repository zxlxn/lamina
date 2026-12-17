from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any, Callable, Literal

from app.schemas import (
    GuitarTone,
    MidiBackendType,
    MidiCleanOptions,
    MidiEngineInfo,
    MidiTrackName,
    StemName,
)
from app.services.cache import write_json_atomic
from app.services.midi.clean_guitar_transcriber import (
    is_hf_midi_available,
    transcribe_clean_guitar_hf,
)
from app.services.midi.cleaner import (
    NO_DEFAULT_KEY_SNAP_TRACKS,
    clean_notes,
)
from app.services.midi.dettato_transcriber import (
    DETTATO_SR,
    DettatoPitchedTranscriber,
    JobPausedException,
    count_active_chunks,
    is_dettato_available,
    load_mono_16k,
)
from app.services.midi.drum_transcriber import transcribe_drums
from app.services.midi.exporter import (
    GM_PROGRAMS,
    write_multitrack_midi,
    write_notes_json,
    write_single_track_midi,
)
from app.services.midi.fcpe_transcriber import (
    FCPE_SR,
    correct_guitar_solo_with_fcpe,
    extract_fcpe_f0,
    is_fcpe_available,
    transcribe_monophonic_fcpe,
)
from app.services.midi.guitar_ensemble import ensemble_validate_guitar_notes
from app.services.midi.guitar_preprocess import (
    classify_guitar_tone,
    merge_sustain_notes,
    preprocess_guitar_audio,
    suppress_guitar_overtone_ghosts,
)
from app.services.midi.multi_guitar_split import (
    _chord_density,
    rebalance_guitar_roles,
    split_guitar_notes,
)
from app.services.midi.pitched_transcriber import transcribe_pitched
from app.services.midi.types import NoteEvent

logger = logging.getLogger(__name__)
from app.services.separation.base import cleanup_memory

ProgressCallback = Callable[[float, str], None]
UnitProgressCallback = Callable[[float, str, int, int, float], None]
DETTATO_PRECISION_STEMS: set[StemName] = {"vocals", "guitar", "bass", "piano"}


def list_midi_engines() -> list[MidiEngineInfo]:
    dettato_ready = is_dettato_available()
    return [
        MidiEngineInfo(
            id="dettato",
            available=dettato_ready,
            detail=(
                "Dettato HD (Stage 1 Transcriber + Stage 2 Evidence, 30s chunked)"
                if dettato_ready
                else "dettato package is not installed"
            ),
        ),
        MidiEngineInfo(
            id="basic_pitch",
            available=True,
            detail="Basic Pitch ONNX (CUDA/DML/CoreML/CPU) with DSP Pitch Fallback",
        ),
    ]


def compute_midi_options_hash(options: MidiCleanOptions) -> str:
    canonical = json.dumps(options.model_dump(), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


def _serialize_notes(notes: list[NoteEvent]) -> list[dict[str, Any]]:
    return [
        {
            "pitch": int(n.pitch),
            "start": float(n.start),
            "end": float(n.end),
            "velocity": int(n.velocity),
            "pan_score": float(n.pan_score),
        }
        for n in notes
    ]


def _deserialize_notes(raw: list[dict[str, Any]]) -> list[NoteEvent]:
    return [
        NoteEvent(
            pitch=int(n["pitch"]),
            start=float(n["start"]),
            end=float(n["end"]),
            velocity=int(n.get("velocity", 90)),
            pan_score=float(n.get("pan_score", 0.0)),
        )
        for n in raw
    ]


def _dedup_cross_guitar_leakage(
    lead_notes: list[NoteEvent],
    rhythm_notes: list[NoteEvent],
    window_s: float = 0.03,
) -> tuple[list[NoteEvent], list[NoteEvent]]:
    """Remove duplicate same-pitch bleed across lead/rhythm stereo channels."""
    if not lead_notes or not rhythm_notes:
        return lead_notes, rhythm_notes
    drop_lead: set[int] = set()
    drop_rhythm: set[int] = set()
    for li, ln in enumerate(lead_notes):
        for ri, rn in enumerate(rhythm_notes):
            if ri in drop_rhythm:
                continue
            if ln.pitch != rn.pitch:
                continue
            if abs(ln.start - rn.start) <= window_s:
                if rn.velocity > ln.velocity + 8:
                    drop_lead.add(li)
                    break
                else:
                    drop_rhythm.add(ri)
    kept_lead = [n for idx, n in enumerate(lead_notes) if idx not in drop_lead]
    kept_rhythm = [n for idx, n in enumerate(rhythm_notes) if idx not in drop_rhythm]
    return kept_lead, kept_rhythm


def run_midi_transcription_pipeline(
    sha256: str,
    stem_paths: dict[StemName, Path],
    midi_dir: Path,
    options: MidiCleanOptions,
    bpm: float,
    key_tonic: str,
    key_mode: Literal["major", "minor"],
    key_label: str,
    onnx_model_path: Path | None = None,
    ffmpeg_bin: str = "ffmpeg",
    on_progress: ProgressCallback | None = None,
    on_unit_progress: UnitProgressCallback | None = None,
    beat_times: list[float] | None = None,
    downbeat_times: list[float] | None = None,
    downbeat_offset: float = 0.0,
    checkpoint_path: Path | None = None,
    pause_flag_path: Path | None = None,
    instrument_presence: dict[str, Any] | None = None,
    guitar_lead_side: str | None = None,
) -> dict[str, Any]:
    """Transcribe active stems (Dettato HD + 3-Zone guitar split + tone/overtone clean), supporting checkpoints."""
    options_hash = compute_midi_options_hash(options)
    midi_dir.mkdir(parents=True, exist_ok=True)

    forced_stems: set[str] = set(options.force_transcribe_stems or [])
    skipped_from_presence: set[str] = set()
    detected_guitar_count: int | None = None
    guitar_mix_archetype = "unified"
    if isinstance(instrument_presence, dict):
        raw_skipped = instrument_presence.get("skipped_midi_stems") or []
        skipped_from_presence = {str(s) for s in raw_skipped}
        raw_gc = instrument_presence.get("guitar_count")
        if raw_gc in (0, 1, 2):
            detected_guitar_count = int(raw_gc)
        raw_arch = instrument_presence.get("guitar_mix_archetype")
        if raw_arch in ("unified", "panned_twin", "wide_rhythm_center_lead"):
            guitar_mix_archetype = str(raw_arch)
    effective_skip_stems = skipped_from_presence - forced_stems
    detected_guitar_tone: GuitarTone | None = None

    def _should_pause() -> bool:
        return pause_flag_path is not None and pause_flag_path.exists()

    checkpoint: dict[str, Any] = {
        "sha256": sha256,
        "options_hash": options_hash,
        "completed_stems": {},
        "backends_used": [],
        "backend_details": [],
        "guitar_split_stats": {},
        "in_progress": None,
    }
    if checkpoint_path is not None and checkpoint_path.exists():
        try:
            loaded = json.loads(checkpoint_path.read_text(encoding="utf-8"))
            if (
                loaded.get("sha256") == sha256
                and loaded.get("options_hash") == options_hash
            ):
                checkpoint.update(loaded)
        except Exception:
            pass

    def _save_checkpoint() -> None:
        if checkpoint_path is not None:
            write_json_atomic(checkpoint_path, checkpoint)

    completed_stems: dict[str, list[dict[str, Any]]] = dict(
        checkpoint.get("completed_stems") or {}
    )
    backends_used: list[MidiBackendType] = list(checkpoint.get("backends_used") or [])
    backend_details: list[str] = list(checkpoint.get("backend_details") or [])
    guitar_split_stats: dict[str, Any] = dict(
        checkpoint.get("guitar_split_stats") or {}
    )

    raw_tracks: dict[MidiTrackName, list[NoteEvent]] = {}
    for k, v in completed_stems.items():
        if k in ("vocals", "drums", "bass", "guitar", "guitar_lead", "guitar_rhythm", "piano", "other"):
            raw_tracks[k] = _deserialize_notes(v)  # type: ignore[index]

    guitar_left_wav = stem_paths["guitar"].parent / "guitar_left.wav"
    guitar_right_wav = stem_paths["guitar"].parent / "guitar_right.wav"
    should_split_guitar = bool(options.multi_guitar_split)
    has_stereo_guitar_split = (
        should_split_guitar
        and (detected_guitar_count is None or detected_guitar_count >= 2 or "guitar" in forced_stems)
        and guitar_left_wav.exists()
        and guitar_right_wav.exists()
    )

    pitched_steps: list[tuple[StemName, float, float, str]] = [
        ("vocals", 12.0, 27.0, "transcribing_vocals"),
        ("guitar", 27.0, 44.0, "transcribing_guitar"),
        ("bass", 47.0, 60.0, "transcribing_bass"),
        ("piano", 60.0, 74.0, "transcribing_piano"),
        ("other", 74.0, 81.0, "transcribing_other"),
    ]

    force_dsp = os.environ.get("LAMINA_FORCE_DSP_MIDI") == "1"
    use_dettato = (
        options.midi_engine == "dettato"
        and not force_dsp
        and is_dettato_available()
    )
    dettato_runner: DettatoPitchedTranscriber | None = None
    dettato_load_error: str | None = None
    total_infer_chunks = 0
    inferred_done = 0

    if use_dettato:
        if on_progress:
            on_progress(10.0, "loading_dettato_model")
        try:
            dettato_runner = DettatoPitchedTranscriber()
            dettato_runner.load_models()
        except Exception as exc:
            dettato_load_error = (
                f"Dettato failed to load ({type(exc).__name__}: {exc}); "
                "fell back to Basic Pitch/DSP"
            )
            if dettato_runner is not None:
                dettato_runner.close()
            dettato_runner = None

    def _transcribe_single_source(
        source_key: str,
        audio_path: Path,
        stem_for_bounds: StemName,
        p_start: float,
        p_end: float,
        stage_label: str,
        apply_guitar_pre: bool = False,
    ) -> tuple[list[NoteEvent], MidiBackendType, str]:
        nonlocal inferred_done, detected_guitar_tone
        preloaded_arr: tuple[Any, int] | None = None
        if apply_guitar_pre:
            if on_progress and options.guitar_de_distortion:
                on_progress(p_start, "preprocessing_guitar")
            y_g16 = load_mono_16k(audio_path, ffmpeg_bin=ffmpeg_bin)
            if detected_guitar_tone is None:
                detected_guitar_tone = classify_guitar_tone(y_g16, sr=DETTATO_SR)
            if options.guitar_de_distortion:
                y_g16 = preprocess_guitar_audio(y_g16, sr=DETTATO_SR)
            preloaded_arr = (y_g16, DETTATO_SR)

        in_prog = checkpoint.get("in_progress")
        initial_chunks: dict[int, list[NoteEvent]] | None = None
        if isinstance(in_prog, dict) and in_prog.get("key") == source_key:
            raw_chunk_map = in_prog.get("chunks") or {}
            initial_chunks = {
                int(ck): _deserialize_notes(cv) for ck, cv in raw_chunk_map.items()
            }
        else:
            checkpoint["in_progress"] = {"key": source_key, "chunks": {}}

        def _on_chunk_checkpoint(chunk_idx: int, chunk_notes: list[NoteEvent]) -> None:
            cur_prog = checkpoint.get("in_progress")
            if not isinstance(cur_prog, dict) or cur_prog.get("key") != source_key:
                cur_prog = {"key": source_key, "chunks": {}}
                checkpoint["in_progress"] = cur_prog
            cur_prog["chunks"][str(chunk_idx)] = _serialize_notes(chunk_notes)
            _save_checkpoint()

        if options.midi_engine == "dettato" and stem_for_bounds in ("vocals", "bass") and is_fcpe_available():
            try:
                if _should_pause():
                    raise JobPausedException(f"Transcription paused before {stem_for_bounds}")
                notes, backend, detail = transcribe_monophonic_fcpe(
                    audio_path=audio_path,
                    stem_name=stem_for_bounds,
                    ffmpeg_bin=ffmpeg_bin,
                )
                del preloaded_arr
                checkpoint["in_progress"] = None
                if on_progress:
                    on_progress(p_end, stage_label)
                return notes, backend, detail
            except JobPausedException:
                raise
            except Exception as exc:
                logger.warning(
                    "TorchFCPE failed on %s (%s: %s); falling back to Dettato",
                    stem_for_bounds,
                    type(exc).__name__,
                    exc,
                )

        if (
            options.midi_engine == "dettato"
            and stem_for_bounds == "guitar"
            and detected_guitar_tone == "clean_acoustic"
            and is_hf_midi_available()
        ):
            try:
                if _should_pause():
                    raise JobPausedException("Transcription paused before clean guitar HF")
                notes, backend, detail = transcribe_clean_guitar_hf(
                    audio_path=audio_path,
                    ffmpeg_bin=ffmpeg_bin,
                )
                del preloaded_arr
                checkpoint["in_progress"] = None
                if on_progress:
                    on_progress(p_end, stage_label)
                return notes, backend, detail
            except JobPausedException:
                raise
            except Exception as exc:
                logger.warning(
                    "hf-midi-transcription failed on clean guitar (%s: %s); falling back to Dettato",
                    type(exc).__name__,
                    exc,
                )

        if dettato_runner is not None and stem_for_bounds in DETTATO_PRECISION_STEMS:
            if preloaded_arr is not None:
                y_arr, sr_val = preloaded_arr
            else:
                y_arr = load_mono_16k(audio_path, ffmpeg_bin=ffmpeg_bin)
                sr_val = DETTATO_SR

            def _on_dettato_chunk(
                _idx: int,
                _tot: int,
                c_stage: str,
                was_inferred: bool,
            ) -> None:
                nonlocal inferred_done
                if not was_inferred:
                    return
                inferred_done += 1
                if on_unit_progress and total_infer_chunks > 0:
                    unit_pct = 12.0 + min(1.0, inferred_done / total_infer_chunks) * 62.0
                    on_unit_progress(
                        round(unit_pct, 1),
                        c_stage,
                        inferred_done,
                        total_infer_chunks,
                        4.0,
                    )

            notes, backend, detail = dettato_runner.transcribe_array(
                y_arr,
                sr=sr_val,
                stem_name=stem_for_bounds,
                on_progress=on_progress,
                progress_range=(p_start, p_end),
                on_chunk_done=_on_dettato_chunk,
                initial_chunk_notes=initial_chunks,
                on_checkpoint=_on_chunk_checkpoint,
                should_pause=_should_pause,
            )
            if stem_for_bounds == "guitar" and notes:
                ens_start = max(p_start, p_end - 2.0)
                notes, ens_stats = ensemble_validate_guitar_notes(
                    notes=notes,
                    audio_path=audio_path,
                    onnx_model_path=onnx_model_path,
                    ffmpeg_bin=ffmpeg_bin,
                    preloaded_audio=(y_arr, sr_val),
                    should_pause=_should_pause,
                    on_progress=on_progress,
                    progress_range=(ens_start, p_end),
                    timeout_seconds=25.0,
                )
                prev_ens = guitar_split_stats.get("ensemble")
                if isinstance(prev_ens, dict):
                    guitar_split_stats["ensemble"] = {
                        k: int(prev_ens.get(k, 0)) + int(ens_stats.get(k, 0))
                        for k in ("confirmed", "removed_ghosts", "kept_unconfirmed")
                    }
                else:
                    guitar_split_stats["ensemble"] = ens_stats
            del y_arr
        else:
            if _should_pause():
                raise JobPausedException("Transcription paused before stem")
            notes, backend, detail = transcribe_pitched(
                audio_path=audio_path,
                stem_name=stem_for_bounds,
                onnx_model_path=onnx_model_path,
                ffmpeg_bin=ffmpeg_bin,
                preloaded_audio=preloaded_arr,
            )
            if stem_for_bounds == "other" and dettato_runner is not None:
                detail = f"Fast other-stem pass | {detail}"
            elif dettato_load_error:
                detail = f"{dettato_load_error} | {detail}"
            if on_progress:
                on_progress(p_end, stage_label)

        del preloaded_arr
        checkpoint["in_progress"] = None
        if on_progress:
            on_progress(p_end, stage_label)
        return notes, backend, detail

    try:
        if dettato_runner is not None:
            fcpe_ready = is_fcpe_available()
            for stem, _ps, _pe, _st in pitched_steps:
                if stem not in DETTATO_PRECISION_STEMS or stem in effective_skip_stems:
                    continue
                if fcpe_ready and stem in ("vocals", "bass"):
                    continue
                if stem == "guitar" and has_stereo_guitar_split:
                    for side_path in (guitar_left_wav, guitar_right_wav):
                        y_scan = load_mono_16k(side_path, ffmpeg_bin=ffmpeg_bin)
                        if options.guitar_de_distortion:
                            y_scan = preprocess_guitar_audio(y_scan, sr=DETTATO_SR)
                        total_infer_chunks += count_active_chunks(y_scan, sr=DETTATO_SR)
                        del y_scan
                else:
                    y_scan = load_mono_16k(stem_paths[stem], ffmpeg_bin=ffmpeg_bin)
                    if stem == "guitar" and options.guitar_de_distortion:
                        y_scan = preprocess_guitar_audio(y_scan, sr=DETTATO_SR)
                    total_infer_chunks += count_active_chunks(y_scan, sr=DETTATO_SR)
                    del y_scan
            if on_unit_progress and total_infer_chunks > 0:
                on_unit_progress(12.0, "transcribing_vocals", 0, total_infer_chunks, 4.0)

        for stem, p_start, p_end, stage in pitched_steps:
            if _should_pause():
                raise JobPausedException(f"Transcription paused before {stem}")

            if stem in effective_skip_stems:
                continue

            # Skip stem if already completed in checkpoint
            if stem == "guitar" and should_split_guitar:
                if (
                    ("guitar_lead" in completed_stems and "guitar_rhythm" in completed_stems)
                    or "guitar" in completed_stems
                ):
                    continue
            elif stem in completed_stems:
                continue

            if on_progress:
                on_progress(p_start, stage)

            if stem == "guitar" and has_stereo_guitar_split:
                mid_p = 0.5 * (p_start + p_end)
                if "guitar_left_tmp" in completed_stems:
                    left_notes = _deserialize_notes(completed_stems["guitar_left_tmp"])
                else:
                    left_notes, l_back, l_det = _transcribe_single_source(
                        "guitar_left",
                        guitar_left_wav,
                        "guitar",
                        p_start,
                        mid_p,
                        stage,
                        apply_guitar_pre=True,
                    )
                    if options.sustain_merge_gap_ms > 0:
                        left_notes = merge_sustain_notes(
                            left_notes, max_gap_ms=options.sustain_merge_gap_ms
                        )
                    for ln in left_notes:
                        ln.pan_score = -0.8
                    completed_stems["guitar_left_tmp"] = _serialize_notes(left_notes)
                    backends_used.append(l_back)
                    backend_details.append(f"guitar_left: {l_det}")
                    checkpoint["completed_stems"] = completed_stems
                    checkpoint["backends_used"] = backends_used
                    checkpoint["backend_details"] = backend_details
                    _save_checkpoint()

                if _should_pause():
                    raise JobPausedException("Transcription paused between stereo guitars")

                right_notes, r_back, r_det = _transcribe_single_source(
                    "guitar_right",
                    guitar_right_wav,
                    "guitar",
                    mid_p,
                    p_end,
                    stage,
                    apply_guitar_pre=True,
                )
                if options.sustain_merge_gap_ms > 0:
                    right_notes = merge_sustain_notes(
                        right_notes, max_gap_ms=options.sustain_merge_gap_ms
                    )
                for rn in right_notes:
                    rn.pan_score = 0.8

                if detected_guitar_tone is not None:
                    left_notes, _ = suppress_guitar_overtone_ghosts(
                        left_notes, tone=detected_guitar_tone
                    )
                    right_notes, _ = suppress_guitar_overtone_ghosts(
                        right_notes, tone=detected_guitar_tone
                    )

                if guitar_mix_archetype == "wide_rhythm_center_lead":
                    lead_raw, rhythm_raw, lead_side = left_notes, right_notes, "left"
                elif left_notes and right_notes:
                    left_score = (sum(n.pitch for n in left_notes) / len(left_notes)) - (
                        12.0 * _chord_density(left_notes)
                    )
                    right_score = (sum(n.pitch for n in right_notes) / len(right_notes)) - (
                        12.0 * _chord_density(right_notes)
                    )
                    if abs(right_score - left_score) < 1.5 and guitar_lead_side in ("left", "right"):
                        lead_side = "right" if guitar_lead_side == "right" else "left"
                    elif right_score >= left_score:
                        lead_side = "right"
                    else:
                        lead_side = "left"
                    if lead_side == "right":
                        lead_raw, rhythm_raw = right_notes, left_notes
                    else:
                        lead_raw, rhythm_raw = left_notes, right_notes
                elif guitar_lead_side == "right" or (right_notes and not left_notes):
                    lead_raw, rhythm_raw, lead_side = right_notes, left_notes, "right"
                else:
                    lead_raw, rhythm_raw, lead_side = left_notes, right_notes, "left"

                lead_raw, rhythm_raw = _dedup_cross_guitar_leakage(lead_raw, rhythm_raw)
                lead_notes, rhythm_notes, collisions = rebalance_guitar_roles(
                    lead_raw, rhythm_raw
                )
                fcpe_solo_fixes = 0
                if (
                    options.midi_engine == "dettato"
                    and lead_notes
                    and is_fcpe_available()
                ):
                    try:
                        lead_wav = (
                            guitar_left_wav
                            if lead_side == "left"
                            else guitar_right_wav
                        )
                        y_lead = load_mono_16k(lead_wav, ffmpeg_bin=ffmpeg_bin)
                        f0_lead, hop_sec, _b = extract_fcpe_f0(
                            y_lead, sr=FCPE_SR, f0_min=75.0, f0_max=1320.0
                        )
                        lead_notes, fcpe_solo_fixes = correct_guitar_solo_with_fcpe(
                            lead_notes, f0_lead, hop_sec=hop_sec
                        )
                        del y_lead
                    except Exception as exc:
                        logger.warning(
                            "TorchFCPE solo correction failed (%s: %s); keeping original lead notes",
                            type(exc).__name__,
                            exc,
                        )
                raw_tracks["guitar_lead"] = lead_notes
                raw_tracks["guitar_rhythm"] = rhythm_notes
                completed_stems.pop("guitar_left_tmp", None)
                completed_stems["guitar_lead"] = _serialize_notes(lead_notes)
                completed_stems["guitar_rhythm"] = _serialize_notes(rhythm_notes)
                strategy_label = (
                    "wide_rhythm_center_lead"
                    if guitar_mix_archetype == "wide_rhythm_center_lead"
                    else "panned_twin"
                )
                guitar_split_stats = {
                    "split_strategy": strategy_label,
                    "archetype": guitar_mix_archetype,
                    "lead_side": lead_side,
                    "collision_clusters": collisions,
                    "fcpe_solo_fixes": fcpe_solo_fixes,
                    "effective_guitar_count": 2,
                    "guitar_tone": detected_guitar_tone or "clean_acoustic",
                }
                backends_used.append(r_back)
                backend_details.append(f"guitar_right: {r_det}")
                checkpoint["completed_stems"] = completed_stems
                checkpoint["backends_used"] = backends_used
                checkpoint["backend_details"] = backend_details
                checkpoint["guitar_split_stats"] = guitar_split_stats
                _save_checkpoint()
                cleanup_memory()
                continue

            notes, backend, detail = _transcribe_single_source(
                stem,
                stem_paths[stem],
                stem,
                p_start,
                p_end,
                stage,
                apply_guitar_pre=(stem == "guitar"),
            )
            backends_used.append(backend)
            backend_details.append(f"{stem}: {detail}")

            if stem == "guitar" and options.sustain_merge_gap_ms > 0:
                notes = merge_sustain_notes(
                    notes, max_gap_ms=options.sustain_merge_gap_ms
                )
            if stem == "guitar" and detected_guitar_tone is not None:
                notes, _ = suppress_guitar_overtone_ghosts(
                    notes, tone=detected_guitar_tone
                )

            if stem == "guitar" and should_split_guitar:
                if on_progress:
                    on_progress(45.0, "splitting_multi_guitar")
                lead_notes, rhythm_notes, split_meta = split_guitar_notes(
                    notes,
                    audio_path=stem_paths["guitar"],
                    ffmpeg_bin=ffmpeg_bin,
                    bpm=bpm,
                )
                coexist_ratio = float(split_meta.get("coexistence_ratio") or 0.0)
                is_dual_bar = (
                    (
                        (coexist_ratio >= 0.10 and bool(lead_notes) and bool(rhythm_notes))
                        or detected_guitar_count is None
                        or detected_guitar_count == 2
                        or "guitar" in forced_stems
                    )
                )
                if is_dual_bar:
                    fcpe_solo_fixes = 0
                    if (
                        options.midi_engine == "dettato"
                        and lead_notes
                        and is_fcpe_available()
                    ):
                        try:
                            y_g = load_mono_16k(stem_paths["guitar"], ffmpeg_bin=ffmpeg_bin)
                            f0_g, hop_sec, _b = extract_fcpe_f0(
                                y_g, sr=FCPE_SR, f0_min=75.0, f0_max=1320.0
                            )
                            lead_notes, fcpe_solo_fixes = correct_guitar_solo_with_fcpe(
                                lead_notes, f0_g, hop_sec=hop_sec
                            )
                            del y_g
                        except Exception as exc:
                            logger.warning(
                                "TorchFCPE unified solo correction failed (%s: %s)",
                                type(exc).__name__,
                                exc,
                            )
                    guitar_split_stats = {
                        **split_meta,
                        "split_strategy": "unified_bar_split",
                        "archetype": guitar_mix_archetype,
                        "fcpe_solo_fixes": fcpe_solo_fixes,
                        "effective_guitar_count": 2,
                        "guitar_tone": detected_guitar_tone or "clean_acoustic",
                    }
                    raw_tracks["guitar_lead"] = lead_notes
                    raw_tracks["guitar_rhythm"] = rhythm_notes
                    completed_stems["guitar_lead"] = _serialize_notes(lead_notes)
                    completed_stems["guitar_rhythm"] = _serialize_notes(rhythm_notes)
                else:
                    guitar_split_stats = {
                        **split_meta,
                        "split_strategy": "single_guitar",
                        "archetype": guitar_mix_archetype,
                        "effective_guitar_count": 1,
                        "guitar_tone": detected_guitar_tone or "clean_acoustic",
                    }
                    raw_tracks["guitar"] = notes
                    completed_stems["guitar"] = _serialize_notes(notes)
            else:
                if stem == "guitar":
                    guitar_split_stats = {
                        "split_strategy": "single_guitar",
                        "archetype": guitar_mix_archetype,
                        "effective_guitar_count": 1,
                        "guitar_tone": detected_guitar_tone or "clean_acoustic",
                    }
                raw_tracks[stem] = notes
                completed_stems[stem] = _serialize_notes(notes)

            checkpoint["completed_stems"] = completed_stems
            checkpoint["backends_used"] = backends_used
            checkpoint["backend_details"] = backend_details
            checkpoint["guitar_split_stats"] = guitar_split_stats
            _save_checkpoint()
            cleanup_memory()
    finally:
        if dettato_runner is not None:
            dettato_runner.close()

    if _should_pause():
        raise JobPausedException("Transcription paused before drums")

    if "drums" not in completed_stems and "drums" not in effective_skip_stems:
        if on_progress:
            on_progress(82.0, "transcribing_drums")
        drum_notes = transcribe_drums(
            stem_paths["drums"],
            ffmpeg_bin=ffmpeg_bin,
        )
        raw_tracks["drums"] = drum_notes
        completed_stems["drums"] = _serialize_notes(drum_notes)
        checkpoint["completed_stems"] = completed_stems
        _save_checkpoint()
        if on_progress:
            on_progress(88.0, "transcribing_drums")
        cleanup_memory()

    if _should_pause():
        raise JobPausedException("Transcription paused before MIDI cleaning")

    if on_progress:
        on_progress(90.0, "cleaning_midi")

    cleaned_tracks: dict[MidiTrackName, list[NoteEvent]] = {}
    track_summaries: list[dict[str, Any]] = []
    total_clean_tracks = max(1, len(raw_tracks))

    for track_idx, (track_name, raw_notes) in enumerate(raw_tracks.items()):
        if _should_pause():
            raise JobPausedException("Transcription paused during MIDI cleaning")
        is_drum = track_name == "drums"
        if is_drum:
            effective_key_snap = False
        elif track_name in NO_DEFAULT_KEY_SNAP_TRACKS:
            effective_key_snap = options.key_snap_guitar_bass
        else:
            effective_key_snap = options.key_snap

        cleaned, stats = clean_notes(
            notes=raw_notes,
            bpm=bpm,
            key_tonic=key_tonic,
            key_mode=key_mode,
            ghost_note_cut=options.ghost_note_cut,
            ghost_note_min_ms=options.ghost_note_min_ms,
            quantize=options.quantize,
            key_snap=effective_key_snap,
            is_drum=is_drum,
            track_name=track_name,
            beat_times=beat_times,
            downbeat_times=downbeat_times,
            downbeat_offset=downbeat_offset,
            guitar_tone=(
                detected_guitar_tone
                if track_name in ("guitar", "guitar_lead", "guitar_rhythm")
                else None
            ),
        )
        cleaned_tracks[track_name] = cleaned

        single_path = midi_dir / f"{track_name}.mid"
        write_single_track_midi(
            notes=cleaned,
            track_name=track_name,
            bpm=bpm,
            output_path=single_path,
        )

        program, _, _label = GM_PROGRAMS[track_name]
        track_summaries.append(
            {
                "track": track_name,
                "program": program,
                "is_drum": is_drum,
                "note_count": stats.cleaned_note_count,
                "raw_note_count": stats.raw_note_count,
                "removed_ghost_notes": stats.removed_ghost_notes,
                "snapped_key_notes": stats.snapped_key_notes,
                "download_url": (
                    f"/api/midi/{sha256}/download/{track_name}?options_hash={options_hash}"
                ),
            }
        )
        if on_progress:
            clean_pct = 90.0 + ((track_idx + 1) / total_clean_tracks) * 5.5
            on_progress(round(clean_pct, 1), "cleaning_midi")

    if _should_pause():
        raise JobPausedException("Transcription paused before multitrack export")

    if on_progress:
        on_progress(96.0, "building_multitrack")

    multitrack_path = midi_dir / "all_multitrack.mid"
    write_multitrack_midi(cleaned_tracks, bpm=bpm, output_path=multitrack_path)
    if on_progress:
        on_progress(98.5, "building_multitrack")

    backend_priority: tuple[MidiBackendType, ...] = (
        "dettato_cuda",
        "dettato_mps",
        "dettato_cpu",
        "hf_guitar_cuda",
        "hf_guitar_mps",
        "hf_guitar_cpu",
        "fcpe_cuda",
        "fcpe_mps",
        "fcpe_cpu",
        "onnx_cuda",
        "onnx_dml",
        "onnx_coreml",
        "onnx_cpu",
    )
    primary_backend: MidiBackendType = next(
        (b for b in backend_priority if b in backends_used),
        "dsp_fallback",
    )

    notes_json_path = midi_dir / "notes.json"
    write_notes_json(
        tracks_notes=cleaned_tracks,
        metadata_summary={
            "sha256": sha256,
            "options_hash": options_hash,
            "midi_engine": options.midi_engine,
            "separation_engine": options.separation_engine,
            "engine": options.separation_engine,
            "bpm": bpm,
            "key_tonic": key_tonic,
            "key_mode": key_mode,
            "key_label": key_label,
            "downbeat_times": downbeat_times or [],
            "downbeat_offset": downbeat_offset,
            "backend": primary_backend,
            "options": options.model_dump(),
        },
        output_path=notes_json_path,
    )
    if on_progress:
        on_progress(99.5, "building_multitrack")

    if checkpoint_path is not None and checkpoint_path.exists():
        checkpoint_path.unlink(missing_ok=True)
    if pause_flag_path is not None and pause_flag_path.exists():
        pause_flag_path.unlink(missing_ok=True)

    cleanup_memory()

    return {
        "sha256": sha256,
        "options_hash": options_hash,
        "midi_engine": options.midi_engine,
        "separation_engine": options.separation_engine,
        "engine": options.separation_engine,
        "bpm": bpm,
        "key_tonic": key_tonic,
        "key_mode": key_mode,
        "key_label": key_label,
        "backend": primary_backend,
        "backend_detail": backend_details[0] if backend_details else "",
        "options": options.model_dump(),
        "guitar_split": guitar_split_stats,
        "skipped_stems": sorted(effective_skip_stems),
        "guitar_tone": detected_guitar_tone,
        "tracks": track_summaries,
        "multitrack_download_url": (
            f"/api/midi/{sha256}/download/all-multitrack?options_hash={options_hash}"
        ),
        "daw_pack_download_url": (
            f"/api/midi/{sha256}/export-daw-pack?engine={options.separation_engine}&options_hash={options_hash}"
        ),
        "notes_json_path": str(notes_json_path),
    }
