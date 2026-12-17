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

export type GuitarSplitStemName = "guitar_1" | "guitar_2";
export type AudioTrackName = StemName | GuitarSplitStemName;

export type GuitarTuningId = "standard" | "eb_standard" | "drop_d";
export type GuitarTuningOption = "auto" | GuitarTuningId;

export type QuantizeGrid = "off" | "1/8" | "1/16";
export type MidiEngineId = "dettato" | "basic_pitch";
export type MidiBackendType =
  | "dettato_cuda"
  | "dettato_mps"
  | "dettato_cpu"
  | "onnx_cuda"
  | "onnx_dml"
  | "onnx_coreml"
  | "onnx_cpu"
  | "dsp_fallback";

export type SeparationEngineId =
  | "htdemucs_6s"
  | "bs_roformer_sw"
  | "roformer_hybrid";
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
export type JobStatus = "queued" | "running" | "paused" | "succeeded" | "failed";

export interface JobCreateRequest {
  sha256: string;
  job_type: JobType;
  force?: boolean;
  options?: Record<string, unknown>;
}

export interface StemPresenceInfo {
  present: boolean;
  relative_db: number;
  active_ratio: number;
  reason?: string;
}

export type GuitarMixArchetype =
  | "unified"
  | "panned_twin"
  | "wide_rhythm_center_lead";

export interface InstrumentPresenceReport {
  stems: Record<StemName, StemPresenceInfo>;
  guitar_count: 0 | 1 | 2;
  guitar_mix_archetype?: GuitarMixArchetype;
  guitar_stereo_pan_std?: number;
  guitar_side_mid_ratio?: number;
  guitar_polyphony_ratio?: number;
  guitar_lr_chroma_corr?: number;
  guitar_lr_fullpitch_corr?: number;
  guitar_lr_centroid_diff_hz?: number;
  guitar_mid_lead_excess?: number;
  guitar_lr_onset_agreement?: number;
  skipped_midi_stems: StemName[];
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
  beat_times?: number[];
  downbeat_times?: number[];
  downbeat_offset?: number;
  tuning_cents?: number;
  instrument_presence?: InstrumentPresenceReport | null;
  guitar_mix_archetype?: GuitarMixArchetype;
  guitar_lead_side?: "left" | "right";
  guitar_center_solo_ratio?: number;
  fallback_engine?: string | null;
  fallback_reason?: string | null;
  stems: Record<StemName, string>;
  peaks: Record<StemName, number[]>;
  guitar_stems?: Partial<Record<GuitarSplitStemName, string>>;
  guitar_peaks?: Partial<Record<GuitarSplitStemName, number[]>>;
}

export interface TrackAnalysisPatchRequest {
  bpm: number;
  key_tonic: string;
  key_mode: "major" | "minor";
  requantize_midi?: boolean;
}

export interface TrackAnalysisPatchResponse {
  sha256: string;
  bpm: number;
  key_tonic: string;
  key_mode: "major" | "minor";
  key_label: string;
  midi_requantized: boolean;
  midi_job_id: string | null;
}

export interface MidiEngineInfo {
  id: MidiEngineId;
  available: boolean;
  detail: string;
}

export interface MidiCleanOptions {
  midi_engine: MidiEngineId;
  separation_engine: SeparationEngineId;
  guitar_de_distortion: boolean;
  sustain_merge_gap_ms: number;
  ghost_note_cut: boolean;
  ghost_note_min_ms: number;
  quantize: QuantizeGrid;
  key_snap: boolean;
  key_snap_guitar_bass: boolean;
  multi_guitar_split: boolean;
  force_transcribe_stems?: StemName[];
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
  midi_engine: MidiEngineId;
  separation_engine: SeparationEngineId;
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
    split_strategy?: string;
    guitar_tone?: string;
    lcr_energy?: {
      left: number;
      center: number;
      right: number;
    };
  };
  skipped_stems?: StemName[];
  guitar_tone?: string | null;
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
  started_at?: number | null;
  elapsed_seconds?: number;
  eta_seconds?: number | null;
  done_units?: number | null;
  total_units?: number | null;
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
  tracks: Partial<Record<AudioTrackName, TrackMixSetting>>;
}

export interface NoteEventDto {
  pitch: number;
  start: number;
  end: number;
  velocity: number;
  pan_score: number;
}

export interface MidiNotesResponse {
  job_id: string;
  sha256: string;
  options_hash: string;
  bpm: number;
  key_label: string;
  tracks: Partial<Record<MidiTrackName, NoteEventDto[]>>;
}

export interface MidiNotesPatchResponse {
  job_id: string;
  sha256: string;
  options_hash: string;
  updated_at: number;
  tracks: MidiTrackSummary[];
}

export interface ScoreBarTiming {
  index: number;
  start_sec: number;
  end_sec: number;
}

export interface FrettedNoteDto {
  pitch: number;
  start: number;
  end: number;
  string: number;
  fret: number;
  velocity: number;
}

export interface AlphaTexResponse {
  job_id: string;
  sha256: string;
  options_hash: string;
  track: MidiTrackName;
  bpm: number;
  bar_duration_sec: number;
  total_bars: number;
  note_count: number;
  bars: ScoreBarTiming[];
  alphatex: string;
  fingerings: FrettedNoteDto[];
  tuning_id?: string | null;
}

export type CatalogFilter = "songs" | "albums" | "artists";
export type LyricsStatus = "synced" | "plain" | "not_found";

export interface CatalogSuggestionsResponse {
  query: string;
  suggestions: string[];
}

export interface CatalogSongItem {
  video_id: string | null;
  track_id: string | null;
  title: string;
  artist: string;
  album: string | null;
  duration_seconds: number | null;
  thumbnail_url: string | null;
  too_long: boolean;
}

export interface CatalogAlbumItem {
  browse_id: string;
  title: string;
  artist: string;
  year: string | null;
  thumbnail_url: string | null;
}

export interface CatalogArtistItem {
  browse_id: string;
  name: string;
  subscribers: string | null;
  thumbnail_url: string | null;
}

export interface CatalogSearchResponse {
  query: string;
  filter: CatalogFilter;
  songs: CatalogSongItem[];
  albums: CatalogAlbumItem[];
  artists: CatalogArtistItem[];
}

export interface CatalogAlbumDetailResponse {
  browse_id: string;
  title: string;
  artist: string;
  year: string | null;
  thumbnail_url: string | null;
  tracks: CatalogSongItem[];
}

export interface CatalogArtistDetailResponse {
  browse_id: string;
  name: string;
  thumbnail_url: string | null;
  top_songs: CatalogSongItem[];
  albums: CatalogAlbumItem[];
}

export interface CatalogImportRequest {
  video_id?: string;
  url?: string;
  title?: string;
  artist?: string;
  album?: string | null;
  thumbnail_url?: string | null;
  duration_seconds?: number | null;
}

export interface LyricLine {
  time_sec: number;
  text: string;
}

export interface TrackEnrichmentResponse {
  sha256: string;
  title: string;
  artist: string | null;
  album: string | null;
  cover_url: string | null;
  lyrics_status: LyricsStatus;
  synced_lines: LyricLine[];
  plain_lyrics: string | null;
  source: string | null;
}

export interface LibraryTrackItem {
  sha256: string;
  title: string;
  artist: string | null;
  album: string | null;
  artwork_url: string | null;
  duration_seconds: number;
  bpm: number | null;
  key_label: string | null;
  has_stems: boolean;
  has_midi: boolean;
  separation_engine: SeparationEngineId | null;
  midi_engine: MidiEngineId | null;
  updated_at: number;
  active_job_id: string | null;
  active_job_type: JobType | null;
  active_job_status: "running" | "queued" | "paused" | "failed" | null;
  active_job_stage: string | null;
  active_job_progress: number | null;
  active_job_eta_seconds: number | null;
  active_job_error: string | null;
  queue_position: number | null;
}

export interface LibraryListResponse {
  tracks: LibraryTrackItem[];
}

export interface LibraryOpenResponse {
  upload: UploadResponse;
  separation: SeparationResult | null;
  midi_result: MidiTranscriptionResult | null;
  midi_job_id: string | null;
  enrichment: TrackEnrichmentResponse | null;
  active_separation_job: JobRecord | null;
  active_midi_job: JobRecord | null;
}

export interface LibraryDeleteResponse {
  sha256: string;
  deleted: boolean;
  removed_jobs: number;
}

export type BundleQuality = "compact" | "high";
export type CpuThreadPreset = "auto_75" | "quiet_50" | "max_100";

export interface BundleImportResponse {
  sha256: string;
  title: string;
  artist: string | null;
  has_stems: boolean;
  has_midi: boolean;
  already_existed: boolean;
  open_result: LibraryOpenResponse;
}

export interface SystemHardwareResponse {
  device: "cuda" | "mps" | "cpu";
  device_label: string;
  gpu_name: string | null;
  cpu_cores: number;
  cpu_thread_preset: CpuThreadPreset;
  cpu_threads: number;
  default_separation_engine: SeparationEngineId;
  cache_size_bytes: number;
  cache_size_mb: number;
  temp_size_bytes: number;
  temp_size_mb: number;
  app_version: string;
}

export interface CacheClearResponse {
  freed_bytes: number;
  freed_mb: number;
  remaining_cache_mb: number;
  removed_tracks: number;
}
