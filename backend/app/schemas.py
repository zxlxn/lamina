from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

StemName = Literal["vocals", "drums", "bass", "guitar", "piano", "other"]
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
MidiBackendType = Literal["onnx_coreml", "onnx_cpu", "dsp_fallback"]

SeparationEngineId = Literal["htdemucs_6s", "roformer_hybrid"]
AudioExportFormat = Literal["mp3", "wav"]

JobType = Literal["analyze_metadata", "separate_stems", "transcribe_midi", "echo_check"]
JobStatus = Literal["queued", "running", "succeeded", "failed"]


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


class TrackMixSetting(BaseModel):
    volume: float = Field(default=1.0, ge=0.0, le=1.5)
    muted: bool = False
    solo: bool = False


class ExportMixRequest(BaseModel):
    engine: SeparationEngineId = "htdemucs_6s"
    format: AudioExportFormat = "mp3"
    tracks: dict[StemName, TrackMixSetting]


class EngineInfo(BaseModel):
    id: SeparationEngineId
    available: bool
    detail: str


class MidiCleanOptions(BaseModel):
    engine: SeparationEngineId = "htdemucs_6s"
    ghost_note_cut: bool = True
    ghost_note_min_ms: float = Field(default=50.0, ge=0.0, le=500.0)
    quantize: QuantizeGrid = "1/16"
    key_snap: bool = True
    multi_guitar_split: bool = True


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
    result: dict[str, Any] | None = None
    error: str | None = None
    stderr: str | None = None


class HealthResponse(BaseModel):
    status: Literal["ok"]
    service: str
    milestone: str
