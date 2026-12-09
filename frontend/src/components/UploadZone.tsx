import { useRef, useState, type ChangeEvent, type DragEvent } from "react";
import { Cpu, FileAudio, RefreshCw, Upload } from "lucide-react";
import { useI18n } from "../i18n/I18nContext";
import type { Messages } from "../i18n/types";
import type {
  EngineInfo,
  JobRecord,
  SeparationEngineId,
  UploadResponse,
} from "../types/api";

interface UploadZoneProps {
  upload: UploadResponse | null;
  uploading: boolean;
  uploadError: string | null;
  engines: EngineInfo[];
  selectedEngine: SeparationEngineId;
  onSelectEngine: (engine: SeparationEngineId) => void;
  job: JobRecord | null;
  jobSubmitting: boolean;
  onUploadFile: (file: File) => void;
  onRunSeparation: (force: boolean) => void;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function translateStage(stage: string, messages: Messages): string {
  const dict = messages.stages as Record<string, string>;
  return dict[stage] ?? stage;
}

export function UploadZone({
  upload,
  uploading,
  uploadError,
  engines,
  selectedEngine,
  onSelectEngine,
  job,
  jobSubmitting,
  onUploadFile,
  onRunSeparation,
}: UploadZoneProps) {
  const { messages } = useI18n();
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [dragActive, setDragActive] = useState(false);

  const handleFiles = (files: FileList | null) => {
    if (!files || files.length === 0) return;
    onUploadFile(files[0]);
  };

  const handleInputChange = (event: ChangeEvent<HTMLInputElement>) => {
    handleFiles(event.target.files);
    event.target.value = "";
  };

  const handleDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragActive(false);
    handleFiles(event.dataTransfer.files);
  };

  const roformerInfo = engines.find((e) => e.id === "roformer_hybrid");
  const roformerAvailable = roformerInfo?.available ?? false;
  const isRunning =
    jobSubmitting || job?.status === "queued" || job?.status === "running";

  return (
    <section className="surface-card" aria-label={messages.upload.sectionTitle}>
      <div className="section-header">
        <h2 className="section-title">{messages.upload.sectionTitle}</h2>
        <span className="section-caption mono-num">
          {messages.upload.formatHint}
        </span>
      </div>

      <div
        className={`dropzone ${dragActive ? "dropzone--active" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setDragActive(true);
        }}
        onDragLeave={() => setDragActive(false)}
        onDrop={handleDrop}
      >
        <div className="dropzone-icon">
          {upload ? <FileAudio size={18} /> : <Upload size={18} />}
        </div>
        <p className="dropzone-title">
          {uploading
            ? messages.upload.dropTitleUploading
            : upload
              ? upload.filename
              : messages.upload.dropTitleEmpty}
        </p>
        <p className="dropzone-hint">{messages.upload.dropSubtitle}</p>
        <div style={{ display: "flex", gap: "8px", marginTop: "4px" }}>
          <button
            type="button"
            className="btn btn--primary"
            disabled={uploading}
            onClick={() => inputRef.current?.click()}
          >
            <Upload size={14} />
            {upload ? messages.upload.replaceTrack : messages.upload.chooseFile}
          </button>
        </div>
        <input
          ref={inputRef}
          type="file"
          accept=".wav,.mp3,.flac,.m4a,audio/*"
          style={{ display: "none" }}
          onChange={handleInputChange}
        />
      </div>

      {uploadError && (
        <div className="alert-error" role="alert">
          <strong>{messages.upload.uploadFailed}</strong>
          <span>{uploadError}</span>
        </div>
      )}

      {upload && (
        <>
          <div className="meta-grid">
            <div className="meta-cell">
              <span className="meta-label">
                {messages.upload.labelFormatProbe}
              </span>
              <span className="meta-value mono-num">
                {upload.metadata.format.toUpperCase()} ·{" "}
                {upload.metadata.extractor} (
                {upload.metadata.probe_ms.toFixed(1)} ms)
              </span>
            </div>
            <div className="meta-cell">
              <span className="meta-label">
                {messages.upload.labelDuration}
              </span>
              <span className="meta-value mono-num">
                {upload.metadata.duration_seconds.toFixed(2)} s
              </span>
            </div>
            <div className="meta-cell">
              <span className="meta-label">
                {messages.upload.labelSampleRateCh}
              </span>
              <span className="meta-value mono-num">
                {upload.metadata.sample_rate} Hz · {upload.metadata.channels}ch
              </span>
            </div>
            <div className="meta-cell">
              <span className="meta-label">
                {messages.upload.labelSizeCache}
              </span>
              <span className="meta-value mono-num">
                {formatBytes(upload.metadata.file_size_bytes)} ·{" "}
                {upload.cached
                  ? messages.upload.cacheHit
                  : messages.upload.cacheMiss}
              </span>
            </div>
            <div className="meta-cell">
              <span className="meta-label">{messages.upload.labelSha256}</span>
              <span className="meta-value mono-num" title={upload.sha256}>
                {upload.sha256.slice(0, 16)}...
              </span>
            </div>
          </div>

          <div className="job-panel">
            <div className="job-toolbar">
              <div>
                <div className="section-title" style={{ fontSize: "13px" }}>
                  {messages.upload.pipelineTitle}
                </div>
                <div className="section-caption">
                  {messages.upload.pipelineSubtitle}
                </div>
              </div>
              <div className="job-actions">
                <select
                  aria-label={messages.upload.engineLabel}
                  className="select-control"
                  value={selectedEngine}
                  disabled={isRunning}
                  onChange={(e) =>
                    onSelectEngine(e.target.value as SeparationEngineId)
                  }
                >
                  <option value="htdemucs_6s">
                    {messages.upload.engineHtdemucs}
                  </option>
                  <option
                    value="roformer_hybrid"
                    disabled={!roformerAvailable}
                  >
                    {messages.upload.engineRoformer}
                    {!roformerAvailable
                      ? ` — ${messages.upload.engineUnavailable}`
                      : ""}
                  </option>
                </select>
                <button
                  type="button"
                  className="btn btn--primary"
                  disabled={isRunning}
                  onClick={() => onRunSeparation(false)}
                >
                  <Cpu size={14} />
                  {messages.upload.runSeparation}
                </button>
                <button
                  type="button"
                  className="btn"
                  disabled={isRunning}
                  onClick={() => onRunSeparation(true)}
                >
                  <RefreshCw size={14} />
                  {messages.upload.forceRerun}
                </button>
              </div>
            </div>

            {job && (
              <>
                <div className="progress-track">
                  <div
                    className="progress-fill"
                    style={{
                      width: `${Math.min(100, Math.max(0, job.progress))}%`,
                    }}
                  />
                </div>
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    flexWrap: "wrap",
                    gap: "8px",
                    fontSize: "12px",
                    color: "#475569",
                  }}
                >
                  <span>
                    {translateStage(job.stage, messages)}
                  </span>
                  <span className="mono-num">
                    {job.progress.toFixed(0)}% ·{" "}
                    {messages.upload.workerPidLabel}=
                    {job.worker_pid ?? "cache"} ·{" "}
                    {job.cached
                      ? messages.upload.cacheSourceLabel
                      : messages.upload.freshSourceLabel}
                  </span>
                </div>

                {job.status === "failed" && (
                  <div className="alert-error" role="alert">
                    <strong>
                      {job.error || messages.upload.jobFailedFallback}
                    </strong>
                    {job.stderr && (
                      <pre className="stderr-pre">{job.stderr}</pre>
                    )}
                  </div>
                )}
              </>
            )}
          </div>
        </>
      )}
    </section>
  );
}
