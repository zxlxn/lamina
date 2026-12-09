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

export type JobType = "analyze_metadata" | "separate_stems" | "echo_check";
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
  result: SeparationResult | Record<string, unknown> | null;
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
