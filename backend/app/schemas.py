from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

StemName = Literal["vocals", "drums", "bass", "guitar", "piano", "other"]
AudioTrackName = Literal[
    "vocals", "drums", "bass", "guitar", "piano", "other", "guitar_1", "guitar_2"
]
STEM_NAMES: tuple[StemName, ...] = (
    "vocals",
    "drums",
    "bass",
    "guitar",
    "piano",
    "other",
)

MidiTrackName = Literal[
    "vocals",
    "drums",
    "bass",
    "guitar",
    "guitar_lead",
    "guitar_rhythm",
    "piano",
    "other",
]
QuantizeGrid = Literal["off", "1/8", "1/16"]
MidiEngineId = Literal["dettato", "basic_pitch"]
MidiBackendType = Literal[
    "dettato_cuda",
    "dettato_mps",
    "dettato_cpu",
    "fcpe_cuda",
    "fcpe_mps",
    "fcpe_cpu",
    "hf_guitar_cuda",
    "hf_guitar_mps",
    "hf_guitar_cpu",
    "onnx_cuda",
    "onnx_dml",
    "onnx_coreml",
    "onnx_cpu",
    "dsp_fallback",
]

GuitarTuningId = Literal["standard", "eb_standard", "drop_d"]
GuitarTuningOption = Literal["auto", "standard", "eb_standard", "drop_d"]
GuitarTone = Literal["clean_acoustic", "distorted_electric"]

GuitarMixArchetype = Literal["unified", "panned_twin", "wide_rhythm_center_lead"]

SeparationEngineId = Literal["htdemucs_6s", "bs_roformer_sw", "roformer_hybrid"]
AudioExportFormat = Literal["mp3", "wav"]

JobType = Literal["analyze_metadata", "separate_stems", "transcribe_midi", "echo_check"]
JobStatus = Literal["queued", "running", "paused", "succeeded", "failed"]


class AudioMetadata(BaseModel):
    format: str
    duration_seconds: float
    sample_rate: int
    channels: int
    file_size_bytes: int
    extractor: Literal["soundfile", "ffprobe"]
    probe_ms: float


class UploadResponse(BaseModel):
    sha256: str
    filename: str
    extension: str
    cached: bool
    metadata: AudioMetadata


class MusicAnalysisResult(BaseModel):
    bpm: float
    key_tonic: str
    key_mode: Literal["major", "minor"]
    key_label: str
    key_confidence: float
    beat_times: list[float] = Field(default_factory=list)
    downbeat_times: list[float] = Field(default_factory=list)
    downbeat_offset: float = 0.0
    tuning_cents: float = 0.0


class TrackAnalysisPatchRequest(BaseModel):
    bpm: float = Field(..., ge=20.0, le=320.0)
    key_tonic: str = Field(..., min_length=1, max_length=4)
    key_mode: Literal["major", "minor"]
    requantize_midi: bool = True


class TrackAnalysisPatchResponse(BaseModel):
    sha256: str
    bpm: float
    key_tonic: str
    key_mode: Literal["major", "minor"]
    key_label: str
    midi_requantized: bool = False
    midi_job_id: str | None = None


class TrackMixSetting(BaseModel):
    volume: float = Field(default=1.0, ge=0.0, le=1.5)
    muted: bool = False
    solo: bool = False


class ExportMixRequest(BaseModel):
    engine: SeparationEngineId = "htdemucs_6s"
    format: AudioExportFormat = "mp3"
    tracks: dict[AudioTrackName, TrackMixSetting]


class EngineInfo(BaseModel):
    id: SeparationEngineId
    available: bool
    detail: str


class MidiEngineInfo(BaseModel):
    id: MidiEngineId
    available: bool
    detail: str


class MidiCleanOptions(BaseModel):
    midi_engine: MidiEngineId = "dettato"
    separation_engine: SeparationEngineId = "htdemucs_6s"
    guitar_de_distortion: bool = True
    sustain_merge_gap_ms: float = Field(default=40.0, ge=0.0, le=200.0)
    ghost_note_cut: bool = True
    ghost_note_min_ms: float = Field(default=50.0, ge=0.0, le=500.0)
    quantize: QuantizeGrid = "1/16"
    key_snap: bool = True
    key_snap_guitar_bass: bool = False
    multi_guitar_split: bool = True
    force_transcribe_stems: list[StemName] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _normalize_engine_aliases(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        payload = dict(data)
        if "engine" in payload:
            raw_engine = payload.pop("engine")
            if raw_engine in ("dettato", "basic_pitch") and "midi_engine" not in payload:
                payload["midi_engine"] = raw_engine
            elif (
                raw_engine in ("htdemucs_6s", "bs_roformer_sw", "roformer_hybrid")
                and "separation_engine" not in payload
            ):
                payload["separation_engine"] = raw_engine
        return payload


class StemPresenceInfo(BaseModel):
    present: bool
    relative_db: float
    active_ratio: float
    reason: str = ""


class InstrumentPresenceReport(BaseModel):
    stems: dict[StemName, StemPresenceInfo]
    guitar_count: Literal[0, 1, 2]
    guitar_mix_archetype: GuitarMixArchetype = "unified"
    guitar_stereo_pan_std: float = 0.0
    guitar_side_mid_ratio: float = 0.0
    guitar_polyphony_ratio: float = 0.0
    guitar_lr_chroma_corr: float = 0.0
    guitar_lr_fullpitch_corr: float = 0.0
    guitar_lr_centroid_diff_hz: float = 0.0
    guitar_mid_lead_excess: float = 0.0
    guitar_lr_onset_agreement: float = 0.0
    skipped_midi_stems: list[StemName] = Field(default_factory=list)


class MidiTrackSummary(BaseModel):
    track: MidiTrackName
    program: int
    is_drum: bool
    note_count: int
    raw_note_count: int
    removed_ghost_notes: int
    snapped_key_notes: int
    download_url: str


class JobCreateRequest(BaseModel):
    sha256: str = Field(..., min_length=64, max_length=64)
    job_type: JobType = "analyze_metadata"
    force: bool = False
    options: dict[str, Any] = Field(default_factory=dict)


class JobRecord(BaseModel):
    job_id: str
    sha256: str
    job_type: JobType
    status: JobStatus
    progress: float = 0.0
    stage: str = "queued"
    cached: bool = False
    worker_pid: int | None = None
    created_at: float
    updated_at: float
    started_at: float | None = None
    elapsed_seconds: float = 0.0
    eta_seconds: float | None = None
    done_units: int | None = None
    total_units: int | None = None
    result: dict[str, Any] | None = None
    error: str | None = None
    stderr: str | None = None


class HealthResponse(BaseModel):
    status: Literal["ok"]
    service: str
    milestone: str


class NoteEventPayload(BaseModel):
    pitch: int = Field(..., ge=0, le=127)
    start: float = Field(..., ge=0.0)
    end: float = Field(..., gt=0.0)
    velocity: int = Field(default=90, ge=1, le=127)
    pan_score: float = Field(default=0.0, ge=-1.0, le=1.0)

    @model_validator(mode="after")
    def _check_end_after_start(self) -> "NoteEventPayload":
        if self.end <= self.start:
            raise ValueError("Note end time must be strictly greater than start time")
        return self


class MidiNotesResponse(BaseModel):
    job_id: str
    sha256: str
    options_hash: str
    bpm: float
    key_label: str
    tracks: dict[MidiTrackName, list[NoteEventPayload]]


class MidiNotesPatchRequest(BaseModel):
    tracks: dict[MidiTrackName, list[NoteEventPayload]]


class MidiNotesPatchResponse(BaseModel):
    job_id: str
    sha256: str
    options_hash: str
    updated_at: float
    tracks: list[MidiTrackSummary]


class ScoreBarTiming(BaseModel):
    index: int
    start_sec: float
    end_sec: float


class FrettedNoteDto(BaseModel):
    pitch: int
    start: float
    end: float
    string: int
    fret: int
    velocity: int


class AlphaTexResponse(BaseModel):
    job_id: str
    sha256: str
    options_hash: str
    track: MidiTrackName
    bpm: float
    bar_duration_sec: float
    total_bars: int
    note_count: int
    bars: list[ScoreBarTiming]
    alphatex: str
    fingerings: list[FrettedNoteDto]
    tuning_id: str | None = None


CatalogFilter = Literal["songs", "albums", "artists"]
LyricsStatus = Literal["synced", "plain", "not_found"]


class CatalogSuggestionsResponse(BaseModel):
    query: str
    suggestions: list[str]


class CatalogSongItem(BaseModel):
    video_id: str | None = None
    track_id: str | None = None
    title: str
    artist: str
    album: str | None = None
    duration_seconds: float | None = None
    thumbnail_url: str | None = None
    too_long: bool = False


class CatalogAlbumItem(BaseModel):
    browse_id: str
    title: str
    artist: str
    year: str | None = None
    thumbnail_url: str | None = None


class CatalogArtistItem(BaseModel):
    browse_id: str
    name: str
    subscribers: str | None = None
    thumbnail_url: str | None = None


class CatalogSearchResponse(BaseModel):
    query: str
    filter: CatalogFilter
    songs: list[CatalogSongItem] = Field(default_factory=list)
    albums: list[CatalogAlbumItem] = Field(default_factory=list)
    artists: list[CatalogArtistItem] = Field(default_factory=list)


class CatalogAlbumDetailResponse(BaseModel):
    browse_id: str
    title: str
    artist: str
    year: str | None = None
    thumbnail_url: str | None = None
    tracks: list[CatalogSongItem]


class CatalogArtistDetailResponse(BaseModel):
    browse_id: str
    name: str
    thumbnail_url: str | None = None
    top_songs: list[CatalogSongItem]
    albums: list[CatalogAlbumItem]


class CatalogImportRequest(BaseModel):
    video_id: str | None = None
    url: str | None = None
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    thumbnail_url: str | None = None
    duration_seconds: float | None = None

    @model_validator(mode="after")
    def _validate_target(self) -> "CatalogImportRequest":
        vid = (self.video_id or "").strip()
        raw_url = (self.url or "").strip()
        title = (self.title or "").strip()
        if not vid and not raw_url and not title:
            raise ValueError("One of video_id, url, or title must be provided")
        return self


class LyricLine(BaseModel):
    time_sec: float
    text: str


class TrackEnrichmentResponse(BaseModel):
    sha256: str
    title: str
    artist: str | None = None
    album: str | None = None
    cover_url: str | None = None
    lyrics_status: LyricsStatus = "not_found"
    synced_lines: list[LyricLine] = Field(default_factory=list)
    plain_lyrics: str | None = None
    source: str | None = None


class LibraryTrackItem(BaseModel):
    sha256: str
    title: str
    artist: str | None = None
    album: str | None = None
    artwork_url: str | None = None
    duration_seconds: float
    bpm: float | None = None
    key_label: str | None = None
    has_stems: bool = False
    has_midi: bool = False
    separation_engine: SeparationEngineId | None = None
    midi_engine: MidiEngineId | None = None
    updated_at: float
    active_job_id: str | None = None
    active_job_type: JobType | None = None
    active_job_status: Literal["running", "queued", "paused", "failed"] | None = None
    active_job_stage: str | None = None
    active_job_progress: float | None = None
    active_job_eta_seconds: float | None = None
    active_job_error: str | None = None
    queue_position: int | None = None


class LibraryListResponse(BaseModel):
    tracks: list[LibraryTrackItem] = Field(default_factory=list)


class LibraryOpenResponse(BaseModel):
    upload: UploadResponse
    separation: dict[str, Any] | None = None
    midi_result: dict[str, Any] | None = None
    midi_job_id: str | None = None
    enrichment: TrackEnrichmentResponse | None = None
    active_separation_job: JobRecord | None = None
    active_midi_job: JobRecord | None = None


class LibraryDeleteResponse(BaseModel):
    sha256: str
    deleted: bool = True
    removed_jobs: int = 0


BundleQuality = Literal["compact", "high"]
CpuThreadPreset = Literal["auto_75", "quiet_50", "max_100"]


class BundleImportResponse(BaseModel):
    sha256: str
    title: str
    artist: str | None = None
    has_stems: bool = False
    has_midi: bool = False
    already_existed: bool = False
    open_result: LibraryOpenResponse


class SystemHardwareResponse(BaseModel):
    device: Literal["cuda", "mps", "cpu"]
    device_label: str
    gpu_name: str | None = None
    cpu_cores: int
    cpu_thread_preset: CpuThreadPreset = "auto_75"
    cpu_threads: int
    default_separation_engine: SeparationEngineId = "htdemucs_6s"
    cache_size_bytes: int
    cache_size_mb: float
    temp_size_bytes: int
    temp_size_mb: float
    app_version: str = "1.1.0"


class SystemSettingsPatchRequest(BaseModel):
    cpu_thread_preset: CpuThreadPreset


class CacheClearRequest(BaseModel):
    pinned_sha256s: list[str] = Field(default_factory=list)
    clear_tracks: bool = False


class CacheClearResponse(BaseModel):
    freed_bytes: int
    freed_mb: float
    remaining_cache_mb: float
    removed_tracks: int = 0
