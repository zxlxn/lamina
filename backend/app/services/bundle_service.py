from __future__ import annotations

import json
import re
import shutil
import stat
import subprocess
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from app.config import resolve_ffmpeg_bin, resolve_ffprobe_bin, subprocess_hidden_kwargs
from app.schemas import (
    BundleImportResponse,
    BundleQuality,
    MidiCleanOptions,
    STEM_NAMES,
    SeparationEngineId,
)
from app.services.audio_metadata import probe_audio_metadata
from app.services.cache import CacheManager, write_json_atomic
from app.services.job_manager import JobManager
from app.services.library_service import (
    _resolve_latest_midi_result,
    _resolve_separation_result,
    open_library_track,
    validate_sha256,
)
from app.services.midi import compute_midi_options_hash
from app.services.midi.fretboard_optimizer import detect_guitar_tuning
from app.services.midi.types import NoteEvent
from app.services.separation.base import compute_waveform_peaks

_MAX_ZIP_ENTRIES = 200
_MAX_ZIP_UNCOMPRESSED_BYTES = 512 * 1024 * 1024
_SAFE_STEM_EXTS = (".ogg", ".mp3", ".wav")
_ALLOWED_ENGINES: set[str] = {"htdemucs_6s", "bs_roformer_sw", "roformer_hybrid"}
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9_.()-]+")


class BundleValidationError(ValueError):
    """Raised when a .lamina archive fails integrity, zip-slip, or schema checks."""


class BundleNotFoundError(FileNotFoundError):
    """Raised when a track or separated stems required for export do not exist."""


def _sanitize_download_name(artist: str | None, title: str, fallback: str) -> str:
    clean_title = (title or "").strip()
    clean_artist = (artist or "").strip()
    base = f"{clean_artist} - {clean_title}" if clean_artist and clean_title else (clean_title or fallback)
    base = base.replace("/", "_").replace("\\", "_").replace("\r", "").replace("\n", "").strip(" .")
    if not base:
        base = "lamina_track"
    return f"{base}.lamina"


def _run_ffmpeg(cmd: list[str], err_prefix: str) -> None:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        check=False,
        **subprocess_hidden_kwargs(),
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"{err_prefix}: {detail or f'exit {proc.returncode}'}")


def _validate_zip_member_path(raw_name: str, info: zipfile.ZipInfo) -> PurePosixPath:
    if "\x00" in raw_name or "\\" in raw_name or raw_name.startswith("/"):
        raise BundleValidationError(f"Unsafe archive member path: {raw_name!r}")
    if re.match(r"^[A-Za-z]:", raw_name):
        raise BundleValidationError(f"Drive-prefixed archive member path forbidden: {raw_name!r}")
    mode = (info.external_attr >> 16) & 0o170000
    if mode == stat.S_IFLNK:
        raise BundleValidationError(f"Symlink entries are forbidden in .lamina archives: {raw_name!r}")

    posix = PurePosixPath(raw_name)
    if posix.is_absolute() or any(part in ("", ".", "..") for part in posix.parts):
        raise BundleValidationError(f"Path traversal member forbidden: {raw_name!r}")
    return posix


def export_lamina_bundle(
    sha256: str,
    cache: CacheManager,
    quality: BundleQuality = "compact",
    ffmpeg_bin: str = "ffmpeg",
) -> tuple[Path, str]:
    """Package stems (Opus 192k or MP3 320k), MIDI, cover, lyrics, and analysis into a .lamina ZIP."""
    clean_sha = validate_sha256(sha256)
    upload = cache.get_upload(clean_sha)
    if upload is None:
        raise BundleNotFoundError(f"Track '{clean_sha}' not found")

    sep_res, sep_engine, _ = _resolve_separation_result(cache, clean_sha)
    if sep_res is None or sep_engine is None:
        raise BundleNotFoundError(
            f"Separated stems not found for '{clean_sha}'. Complete separation before exporting."
        )
    stem_paths = cache.get_all_stem_paths(clean_sha, sep_engine)
    if stem_paths is None:
        raise BundleNotFoundError(f"Stem audio files missing for '{clean_sha}'")

    resolved_ffmpeg = resolve_ffmpeg_bin(ffmpeg_bin)
    codec_ext = "ogg" if quality == "compact" else "mp3"
    encode_sr = "48000" if quality == "compact" else "44100"
    codec_args = (
        ["-c:a", "libopus", "-b:a", "192k", "-vbr", "on"]
        if quality == "compact"
        else ["-c:a", "libmp3lame", "-b:a", "320k"]
    )

    source_meta = cache.get_source_meta(clean_sha) or {}
    enrichment = cache.get_enrichment(clean_sha) or {}
    title = (
        str(enrichment.get("title") or "").strip()
        or str(source_meta.get("title") or "").strip()
        or Path(upload.filename).stem
        or clean_sha[:12]
    )
    artist = (
        str(enrichment.get("artist") or "").strip()
        or str(source_meta.get("artist") or "").strip()
        or None
    )
    album = (
        str(enrichment.get("album") or "").strip()
        or str(source_meta.get("album") or "").strip()
        or None
    )

    midi_res, _ = _resolve_latest_midi_result(cache, clean_sha)
    guitar_split = cache.get_guitar_split_paths(clean_sha, sep_engine)

    work_dir = Path(tempfile.mkdtemp(prefix="lamina_bundle_export_"))
    bundle_tmp = tempfile.NamedTemporaryFile(
        prefix="lamina_export_", suffix=".lamina", delete=False
    )
    bundle_path = Path(bundle_tmp.name)
    bundle_tmp.close()

    try:
        stems_stage = work_dir / "stems"
        stems_stage.mkdir(parents=True, exist_ok=True)
        packaged_stems: list[str] = []

        stem_items: list[tuple[str, Path]] = [(s, stem_paths[s]) for s in STEM_NAMES]
        if guitar_split is not None:
            stem_items.append(("guitar_left", guitar_split["guitar_1"]))
            stem_items.append(("guitar_right", guitar_split["guitar_2"]))

        for stem_key, wav_path in stem_items:
            out_audio = stems_stage / f"{stem_key}.{codec_ext}"
            _run_ffmpeg(
                [
                    resolved_ffmpeg,
                    "-nostdin",
                    "-y",
                    "-v",
                    "error",
                    "-i",
                    str(wav_path),
                    "-ar",
                    encode_sr,
                    "-ac",
                    "2",
                    *codec_args,
                    str(out_audio),
                ],
                f"Failed to encode stem '{stem_key}'",
            )
            packaged_stems.append(stem_key)

        midi_manifest: dict[str, Any] | None = None
        guitar_tuning = "standard"
        midi_files: list[Path] = []
        if midi_res is not None:
            opts_hash = str(midi_res.get("options_hash") or "")
            midi_dir = cache.get_midi_dir(clean_sha, opts_hash) if opts_hash else None
            if midi_dir is not None and midi_dir.exists():
                for candidate in sorted(midi_dir.iterdir()):
                    if candidate.is_file() and (
                        candidate.suffix.lower() == ".mid" or candidate.name == "notes.json"
                    ):
                        midi_files.append(candidate)
                notes_json_path = cache.get_midi_notes_json_path(clean_sha, opts_hash)
                if notes_json_path.exists():
                    try:
                        notes_payload = json.loads(notes_json_path.read_text(encoding="utf-8"))
                        tracks_dict = notes_payload.get("tracks") or {}
                        g_raw = (
                            tracks_dict.get("guitar_lead")
                            or tracks_dict.get("guitar")
                            or []
                        )
                        if g_raw:
                            g_notes = [
                                NoteEvent(
                                    pitch=int(n["pitch"]),
                                    start=float(n["start"]),
                                    end=float(n["end"]),
                                    velocity=int(n.get("velocity", 90)),
                                )
                                for n in g_raw
                            ]
                            guitar_tuning = detect_guitar_tuning(g_notes)
                    except Exception:
                        guitar_tuning = "standard"

            midi_manifest = {
                "options_hash": opts_hash,
                "options": midi_res.get("options") or {},
                "midi_engine": midi_res.get("midi_engine") or "dettato",
                "separation_engine": midi_res.get("separation_engine") or sep_engine,
                "tracks": midi_res.get("tracks") or [],
            }

        cover_path = cache.get_cover_path(clean_sha)
        has_cover = cover_path.exists() and cover_path.stat().st_size > 0

        manifest: dict[str, Any] = {
            "format_version": 1,
            "app_version": "1.2.1",
            "sha256": clean_sha,
            "quality": quality,
            "stem_codec": codec_ext,
            "separation_engine": sep_engine,
            "guitar_tuning": guitar_tuning,
            "track": {
                "filename": upload.filename,
                "title": title,
                "artist": artist,
                "album": album,
                "duration_seconds": upload.metadata.duration_seconds,
                "source_meta": source_meta,
            },
            "analysis": {
                "bpm": float(sep_res.get("bpm") or 120.0),
                "key_tonic": str(sep_res.get("key_tonic") or "C"),
                "key_mode": str(sep_res.get("key_mode") or "major"),
                "key_label": str(sep_res.get("key_label") or "C major"),
                "key_confidence": float(sep_res.get("key_confidence") or 0.0),
                "beat_times": list(sep_res.get("beat_times") or []),
                "downbeat_offset": float(sep_res.get("downbeat_offset") or 0.0),
                "tuning_cents": float(sep_res.get("tuning_cents") or 0.0),
            },
            "lyrics": enrichment if enrichment else None,
            "stems": packaged_stems,
            "has_cover": has_cover,
            "midi": midi_manifest,
        }

        with zipfile.ZipFile(bundle_path, mode="w") as zf:
            zf.writestr(
                "manifest.json",
                json.dumps(manifest, ensure_ascii=False, indent=2),
                compress_type=zipfile.ZIP_DEFLATED,
            )
            for stem_key in packaged_stems:
                src_audio = stems_stage / f"{stem_key}.{codec_ext}"
                zf.write(
                    src_audio,
                    arcname=f"stems/{stem_key}.{codec_ext}",
                    compress_type=zipfile.ZIP_STORED,
                )
            if has_cover:
                zf.write(
                    cover_path,
                    arcname="cover.jpg",
                    compress_type=zipfile.ZIP_STORED,
                )
            for mfile in midi_files:
                zf.write(
                    mfile,
                    arcname=f"midi/{mfile.name}",
                    compress_type=zipfile.ZIP_DEFLATED,
                )

        download_name = _sanitize_download_name(artist, title, clean_sha[:12])
        return bundle_path, download_name
    except Exception:
        bundle_path.unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def import_lamina_bundle(
    bundle_path: Path,
    cache: CacheManager,
    job_manager: JobManager,
    ffmpeg_bin: str = "ffmpeg",
    ffprobe_bin: str = "ffprobe",
) -> BundleImportResponse:
    """Validate and unpack a .lamina ZIP bundle into local cache ready for instant open."""
    if not bundle_path.exists():
        raise BundleValidationError("Uploaded bundle file is missing")

    work_dir = Path(tempfile.mkdtemp(prefix="lamina_bundle_import_"))
    try:
        try:
            zf_ctx = zipfile.ZipFile(bundle_path, mode="r")
        except zipfile.BadZipFile as exc:
            raise BundleValidationError("Invalid .lamina archive (not a valid ZIP file)") from exc

        with zf_ctx as zf:
            infos = zf.infolist()
            if not infos or len(infos) > _MAX_ZIP_ENTRIES:
                raise BundleValidationError(
                    f"Archive entry count out of bounds ({len(infos)})"
                )

            total_uncompressed = 0
            validated_members: dict[str, tuple[zipfile.ZipInfo, PurePosixPath]] = {}
            for info in infos:
                if info.is_dir():
                    continue
                total_uncompressed += max(0, int(info.file_size))
                if total_uncompressed > _MAX_ZIP_UNCOMPRESSED_BYTES:
                    raise BundleValidationError("Archive uncompressed payload exceeds limit")
                rel = _validate_zip_member_path(info.filename, info)
                validated_members[rel.as_posix()] = (info, rel)

            if "manifest.json" not in validated_members:
                raise BundleValidationError("Missing manifest.json inside .lamina archive")

            try:
                manifest_raw = zf.read(validated_members["manifest.json"][0])
                manifest = json.loads(manifest_raw.decode("utf-8"))
            except Exception as exc:
                raise BundleValidationError("Corrupted manifest.json in .lamina archive") from exc

            if not isinstance(manifest, dict) or manifest.get("format_version") != 1:
                raise BundleValidationError("Unsupported .lamina manifest format_version")

            try:
                sha256 = validate_sha256(str(manifest.get("sha256") or ""))
            except Exception as exc:
                raise BundleValidationError("Invalid track SHA-256 in manifest.json") from exc

            sep_engine_raw = str(manifest.get("separation_engine") or "htdemucs_6s")
            if sep_engine_raw not in _ALLOWED_ENGINES:
                raise BundleValidationError(
                    f"Unsupported separation_engine in manifest: {sep_engine_raw!r}"
                )
            sep_engine: SeparationEngineId = sep_engine_raw  # type: ignore[assignment]

            # Safely write all validated members into temporary extract dir
            extract_dir = work_dir / "extracted"
            extract_dir.mkdir(parents=True, exist_ok=True)
            for rel_str, (info, rel_path) in validated_members.items():
                dest = extract_dir.joinpath(*rel_path.parts)
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src_fp, dest.open("wb") as dst_fp:
                    shutil.copyfileobj(src_fp, dst_fp)

        # Locate compressed stem files
        stems_extract_dir = extract_dir / "stems"
        if not stems_extract_dir.is_dir():
            raise BundleValidationError("Missing stems directory in .lamina archive")

        def _find_stem_src(stem_key: str) -> Path | None:
            for ext in _SAFE_STEM_EXTS:
                cand = stems_extract_dir / f"{stem_key}{ext}"
                if cand.is_file():
                    return cand
            return None

        missing_stems = [s for s in STEM_NAMES if _find_stem_src(s) is None]
        if missing_stems:
            raise BundleValidationError(
                f"Missing required stems in .lamina archive: {', '.join(missing_stems)}"
            )

        already_existed = cache.has_upload(sha256)
        resolved_ffmpeg = resolve_ffmpeg_bin(ffmpeg_bin)
        resolved_ffprobe = resolve_ffprobe_bin(ffprobe_bin)

        stems_dir = cache.get_stems_dir(sha256, sep_engine)
        stems_dir.mkdir(parents=True, exist_ok=True)

        decoded_stems: dict[str, Path] = {}
        for stem in STEM_NAMES:
            src_file = _find_stem_src(stem)
            assert src_file is not None
            dst_wav = stems_dir / f"{stem}.wav"
            _run_ffmpeg(
                [
                    resolved_ffmpeg,
                    "-nostdin",
                    "-y",
                    "-v",
                    "error",
                    "-i",
                    str(src_file),
                    "-ar",
                    "44100",
                    "-ac",
                    "2",
                    "-c:a",
                    "pcm_s16le",
                    str(dst_wav),
                ],
                f"Failed to decode imported stem '{stem}'",
            )
            decoded_stems[stem] = dst_wav

        # Optional guitar_left / guitar_right stereo split stems
        guitar_stems_urls: dict[str, str] = {}
        guitar_peaks: dict[str, list[float]] = {}
        g_left_src = _find_stem_src("guitar_left")
        g_right_src = _find_stem_src("guitar_right")
        if g_left_src is not None and g_right_src is not None:
            g_left_wav = stems_dir / "guitar_left.wav"
            g_right_wav = stems_dir / "guitar_right.wav"
            for label, s_path, d_path in (
                ("guitar_left", g_left_src, g_left_wav),
                ("guitar_right", g_right_src, g_right_wav),
            ):
                _run_ffmpeg(
                    [
                        resolved_ffmpeg,
                        "-nostdin",
                        "-y",
                        "-v",
                        "error",
                        "-i",
                        str(s_path),
                        "-ar",
                        "44100",
                        "-ac",
                        "2",
                        "-c:a",
                        "pcm_s16le",
                        str(d_path),
                    ],
                    f"Failed to decode imported stem '{label}'",
                )
            guitar_stems_urls["guitar_1"] = (
                f"/api/audio/{sha256}/stems/guitar_1?engine={sep_engine}"
            )
            guitar_stems_urls["guitar_2"] = (
                f"/api/audio/{sha256}/stems/guitar_2?engine={sep_engine}"
            )
            guitar_peaks["guitar_1"] = compute_waveform_peaks(g_left_wav, num_bins=240)
            guitar_peaks["guitar_2"] = compute_waveform_peaks(g_right_wav, num_bins=240)

        # Ensure upload + playable source audio exist without re-separation
        track_info = dict(manifest.get("track") or {})
        raw_filename = str(track_info.get("filename") or "").strip()
        title = str(track_info.get("title") or "").strip() or (
            Path(raw_filename).stem if raw_filename else sha256[:12]
        )
        artist = str(track_info.get("artist") or "").strip() or None
        album = str(track_info.get("album") or "").strip() or None
        upload_filename = raw_filename or f"{title}.wav"

        if not already_existed:
            reconstructed_src = work_dir / "source.wav"
            mix_inputs: list[str] = []
            for s in STEM_NAMES:
                mix_inputs.extend(["-i", str(decoded_stems[s])])
            _run_ffmpeg(
                [
                    resolved_ffmpeg,
                    "-nostdin",
                    "-y",
                    "-v",
                    "error",
                    *mix_inputs,
                    "-filter_complex",
                    f"amix=inputs={len(STEM_NAMES)}:normalize=0:duration=longest",
                    "-ar",
                    "44100",
                    "-ac",
                    "2",
                    "-c:a",
                    "pcm_s16le",
                    str(reconstructed_src),
                ],
                "Failed to reconstruct mixed audio from imported stems",
            )
            meta = probe_audio_metadata(reconstructed_src, ffprobe_bin=resolved_ffprobe)
            cache.save_upload(
                sha256=sha256,
                temp_file=reconstructed_src,
                extension=".wav",
                filename=Path(upload_filename).with_suffix(".wav").name,
                metadata=meta,
            )

        # Restore album cover & enrichment/source metadata
        cover_extracted = extract_dir / "cover.jpg"
        has_cover = cover_extracted.is_file() and cover_extracted.stat().st_size > 0
        if has_cover:
            target_cover = cache.get_cover_path(sha256)
            target_cover.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(cover_extracted, target_cover)

        raw_source_meta = track_info.get("source_meta")
        if isinstance(raw_source_meta, dict) and raw_source_meta:
            cache.save_source_meta(sha256, raw_source_meta)
        else:
            cache.save_source_meta(
                sha256,
                {
                    "title": title,
                    "artist": artist,
                    "album": album,
                    "duration_seconds": track_info.get("duration_seconds"),
                },
            )

        raw_lyrics = manifest.get("lyrics")
        if isinstance(raw_lyrics, dict):
            enrichment_payload = {**raw_lyrics, "sha256": sha256}
            if has_cover:
                enrichment_payload["cover_url"] = f"/api/catalog/cover/{sha256}"
            cache.save_enrichment(sha256, enrichment_payload)

        # Recompute waveform peaks cleanly & persist separation cache
        analysis = dict(manifest.get("analysis") or {})
        peaks: dict[str, list[float]] = {}
        stem_urls: dict[str, str] = {}
        for stem in STEM_NAMES:
            peaks[stem] = compute_waveform_peaks(decoded_stems[stem], num_bins=240)
            stem_urls[stem] = f"/api/audio/{sha256}/stems/{stem}?engine={sep_engine}"

        sep_result: dict[str, Any] = {
            "sha256": sha256,
            "engine": sep_engine,
            "bpm": float(analysis.get("bpm") or 120.0),
            "key_tonic": str(analysis.get("key_tonic") or "C"),
            "key_mode": str(analysis.get("key_mode") or "major"),
            "key_label": str(analysis.get("key_label") or "C major"),
            "key_confidence": float(analysis.get("key_confidence") or 0.0),
            "beat_times": list(analysis.get("beat_times") or []),
            "downbeat_offset": float(analysis.get("downbeat_offset") or 0.0),
            "tuning_cents": float(analysis.get("tuning_cents") or 0.0),
            "stems": stem_urls,
            "peaks": peaks,
        }
        if guitar_stems_urls:
            sep_result["guitar_stems"] = guitar_stems_urls
            sep_result["guitar_peaks"] = guitar_peaks

        cache.save_job_result(sha256, f"separate_stems__{sep_engine}", sep_result)

        # Restore MIDI directory & result metadata if bundled
        has_midi = False
        midi_extract_dir = extract_dir / "midi"
        midi_manifest = manifest.get("midi")
        if midi_extract_dir.is_dir() and isinstance(midi_manifest, dict):
            raw_opts = midi_manifest.get("options") or {}
            try:
                validated_opts = MidiCleanOptions.model_validate(
                    {**raw_opts, "separation_engine": sep_engine}
                )
            except Exception:
                validated_opts = MidiCleanOptions(separation_engine=sep_engine)

            opts_hash = str(midi_manifest.get("options_hash") or "").strip()
            if not re.fullmatch(r"[A-Za-z0-9_-]{6,32}", opts_hash):
                opts_hash = compute_midi_options_hash(validated_opts)

            target_midi_dir = cache.get_midi_dir(sha256, opts_hash)
            target_midi_dir.mkdir(parents=True, exist_ok=True)
            for item in midi_extract_dir.iterdir():
                if not item.is_file():
                    continue
                if item.suffix.lower() != ".mid" and item.name != "notes.json":
                    continue
                clean_name = _SAFE_FILENAME_RE.sub("_", item.name)
                shutil.copy2(item, target_midi_dir / clean_name)

            notes_exists = cache.get_midi_notes_json_path(sha256, opts_hash).exists()
            multi_exists = cache.get_midi_multitrack_path(sha256, opts_hash).exists()
            if notes_exists and multi_exists:
                rebuilt_tracks: list[dict[str, Any]] = []
                for item in list(midi_manifest.get("tracks") or []):
                    if not isinstance(item, dict) or not item.get("track"):
                        continue
                    t_name = str(item["track"])
                    rebuilt_tracks.append(
                        {
                            **item,
                            "download_url": (
                                f"/api/midi/{sha256}/download/{t_name}?options_hash={opts_hash}"
                            ),
                        }
                    )

                midi_result_payload: dict[str, Any] = {
                    "sha256": sha256,
                    "separation_engine": sep_engine,
                    "midi_engine": str(midi_manifest.get("midi_engine") or "dettato"),
                    "options_hash": opts_hash,
                    "options": validated_opts.model_dump(),
                    "bpm": sep_result["bpm"],
                    "key_tonic": sep_result["key_tonic"],
                    "key_mode": sep_result["key_mode"],
                    "key_label": sep_result["key_label"],
                    "tracks": rebuilt_tracks,
                    "multitrack_download_url": (
                        f"/api/midi/{sha256}/download/all?options_hash={opts_hash}"
                    ),
                    "daw_pack_download_url": (
                        f"/api/midi/{sha256}/download/daw-pack?options_hash={opts_hash}"
                    ),
                }
                cache.save_job_result(
                    sha256, f"transcribe_midi__{opts_hash}", midi_result_payload
                )
                cache.save_latest_midi_hash(sha256, opts_hash)
                write_json_atomic(
                    cache._jobs_cache_dir(sha256) / f"transcribe_midi__{opts_hash}.json",
                    {
                        "sha256": sha256,
                        "cache_key": f"transcribe_midi__{opts_hash}",
                        "result": midi_result_payload,
                    },
                )
                has_midi = True

        open_resp = open_library_track(sha256, cache=cache, job_manager=job_manager)
        return BundleImportResponse(
            sha256=sha256,
            title=title,
            artist=artist,
            has_stems=True,
            has_midi=has_midi or (open_resp.midi_result is not None),
            already_existed=already_existed,
            open_result=open_resp,
        )
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
