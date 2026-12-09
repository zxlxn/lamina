export type ExtractorType = "soundfile" | "ffprobe";

export type StemName =
  | "vocals"
  | "drums"
  | "bass"
  | "guitar"
  | "piano"
  | "other";

export const STEM_NAMES: StemName[] = [
  "vocals",
  "drums",
  "bass",
  "guitar",
  "piano",
  "other",
];

export type MidiTrackName =
  | "vocals"
  | "drums"
  | "bass"
  | "guitar"
  | "guitar_lead"
  | "guitar_rhythm"
  | "piano"
  | "other";

export type QuantizeGrid = "off" | "1/8" | "1/16";
export type MidiBackendType = "onnx_coreml" | "onnx_cpu" | "dsp_fallback";

export type SeparationEngineId = "htdemucs_6s" | "roformer_hybrid";
export type AudioExportFormat = "mp3" | "wav";

export interface AudioMetadata {
  format: string;
  duration_seconds: number;
  sample_rate: number;
  channels: number;
  file_size_bytes: number;
  extractor: ExtractorType;
  probe_ms: number;
}

export interface UploadResponse {
  sha256: string;
  filename: string;
  extension: string;
  cached: boolean;
  metadata: AudioMetadata;
}

export type JobType =
  | "analyze_metadata"
  | "separate_stems"
  | "transcribe_midi"
  | "echo_check";
export type JobStatus = "queued" | "running" | "succeeded" | "failed";

export interface JobCreateRequest {
  sha256: string;
  job_type: JobType;
  force?: boolean;
  options?: Record<string, unknown>;
}

export interface SeparationResult {
  sha256: string;
  engine: SeparationEngineId;
  worker_pid: number;
  bpm: number;
  key_tonic: string;
  key_mode: "major" | "minor";
  key_label: string;
  key_confidence: number;
  stems: Record<StemName, string>;
  peaks: Record<StemName, number[]>;
}

export interface MidiCleanOptions {
  engine: SeparationEngineId;
  ghost_note_cut: boolean;
  ghost_note_min_ms: number;
  quantize: QuantizeGrid;
  key_snap: boolean;
  multi_guitar_split: boolean;
}

export interface MidiTrackSummary {
  track: MidiTrackName;
  program: number;
  is_drum: boolean;
  note_count: number;
  raw_note_count: number;
  removed_ghost_notes: number;
  snapped_key_notes: number;
  download_url: string;
}

export interface MidiTranscriptionResult {
  sha256: string;
  options_hash: string;
  engine: SeparationEngineId;
  bpm: number;
  key_tonic: string;
  key_mode: "major" | "minor";
  key_label: string;
  backend: MidiBackendType;
  backend_detail: string;
  options: MidiCleanOptions;
  guitar_split?: {
    collision_clusters?: number;
    lcr_energy?: {
      left: number;
      center: number;
      right: number;
    };
  };
  tracks: MidiTrackSummary[];
  multitrack_download_url: string;
  daw_pack_download_url: string;
  notes_json_path: string;
}

export interface JobRecord {
  job_id: string;
  sha256: string;
  job_type: JobType;
  status: JobStatus;
  progress: number;
  stage: string;
  cached: boolean;
  worker_pid: number | null;
  created_at: number;
  updated_at: number;
  result:
    | SeparationResult
    | MidiTranscriptionResult
    | Record<string, unknown>
    | null;
  error: string | null;
  stderr: string | null;
}

export interface HealthResponse {
  status: "ok";
  service: string;
  milestone: string;
}

export interface EngineInfo {
  id: SeparationEngineId;
  available: boolean;
  detail: string;
}

export interface TrackMixSetting {
  volume: number; // 0.0 to 1.5
  muted: boolean;
  solo: boolean;
}

export interface ExportMixRequest {
  engine: SeparationEngineId;
  format: AudioExportFormat;
  tracks: Record<StemName, TrackMixSetting>;
}
