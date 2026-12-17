import { useRef, useState, type ChangeEvent, type DragEvent } from "react";
import { FileAudio, RefreshCw, Upload } from "lucide-react";
import { useI18n } from "../i18n/I18nContext";
import type { Messages } from "../i18n/types";
import type {
  CatalogImportRequest,
  JobRecord,
  SeparationEngineId,
  UploadResponse,
} from "../types/api";
import { CatalogBrowser } from "./CatalogBrowser";

interface UploadZoneProps {
  upload: UploadResponse | null;
  uploading: boolean;
  importing: CatalogImportRequest | null;
  uploadError: string | null;
  backendOffline: boolean;
  job: JobRecord | null;
  separationEngine: SeparationEngineId;
  onChangeSeparationEngine: (engine: SeparationEngineId) => void;
  onUploadFile: (file: File) => void;
  onImportTrack: (req: CatalogImportRequest) => void;
  onRetrySeparation: () => void;
}

function stripExtension(filename: string): string {
  const cleaned = filename.replace(/\.[^/.]+$/, "");
  return cleaned || filename;
}

function formatMinutesSeconds(seconds: number): string {
  const safe = Math.max(0, Math.round(seconds));
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

function translateStage(stage: string, messages: Messages): string {
  const dict = messages.stages as Record<string, string>;
  return dict[stage] ?? stage;
}

export function UploadZone({
  upload,
  uploading,
  importing,
  uploadError,
  backendOffline,
  job,
  separationEngine,
  onChangeSeparationEngine,
  onUploadFile,
  onImportTrack,
  onRetrySeparation,
}: UploadZoneProps) {
  const { messages } = useI18n();
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [dragActive, setDragActive] = useState(false);
  const [sourceTab, setSourceTab] = useState<"search" | "upload">("search");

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

  const isSeparating = Boolean(upload && !uploadError);

  return (
    <section className="surface-card landing-card glass-window">
      {backendOffline && (
        <div
          className="alert-error"
          role="alert"
          style={{ marginTop: 0, marginBottom: "14px" }}
        >
          <span>{messages.header.backendOffline}</span>
        </div>
      )}

      {importing && !isSeparating ? (
        <div className="landing-progress-card">
          <div className="landing-track-head">
            {importing.thumbnail_url ? (
              <img
                src={importing.thumbnail_url}
                alt=""
                className="catalog-thumb"
                referrerPolicy="no-referrer"
              />
            ) : (
              <div className="dropzone-icon">
                <FileAudio size={18} strokeWidth={1.5} />
              </div>
            )}
            <div className="landing-track-meta">
              <h2 className="landing-track-title">
                {importing.title || messages.catalog.importingTitle}
              </h2>
              <span className="section-caption">
                {importing.artist
                  ? `${importing.artist} · ${messages.catalog.importingTitle}`
                  : messages.catalog.importingTitle}
              </span>
            </div>
          </div>

          <div className="progress-track">
            <div className="progress-fill progress-fill--indeterminate" />
          </div>
        </div>
      ) : !isSeparating ? (
        <>
          <div className="landing-tabs-head">
            <div className="workspace-seg-group" role="tablist">
              <button
                type="button"
                role="tab"
                aria-selected={sourceTab === "search"}
                className={`workspace-seg-btn ${
                  sourceTab === "search" ? "workspace-seg-btn--active" : ""
                }`}
                onClick={() => setSourceTab("search")}
              >
                {messages.catalog.tabSearch}
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={sourceTab === "upload"}
                className={`workspace-seg-btn ${
                  sourceTab === "upload" ? "workspace-seg-btn--active" : ""
                }`}
                onClick={() => setSourceTab("upload")}
              >
                {messages.catalog.tabUpload}
              </button>
            </div>
          </div>

          {sourceTab === "search" ? (
            <CatalogBrowser
              disabled={uploading || Boolean(importing)}
              onImportTrack={onImportTrack}
            />
          ) : (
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
                <Upload size={18} strokeWidth={1.5} />
              </div>
              <p className="dropzone-title">
                {uploading
                  ? messages.upload.dropTitleUploading
                  : messages.upload.dropTitleEmpty}
              </p>
              <p className="dropzone-hint">{messages.upload.dropSubtitle}</p>
              <p className="section-caption mono-num">
                {messages.upload.formatHint} · .LAMINA
              </p>
              <p className="dropzone-hint">{messages.bundle.dropHint}</p>
              <div style={{ display: "flex", gap: "8px", marginTop: "6px" }}>
                <button
                  type="button"
                  className="btn btn--primary"
                  disabled={uploading}
                  onClick={() => inputRef.current?.click()}
                >
                  <Upload size={14} strokeWidth={1.5} />
                  {messages.upload.chooseFile}
                </button>
              </div>
              <input
                ref={inputRef}
                type="file"
                accept=".wav,.mp3,.flac,.m4a,.lamina,audio/*"
                style={{ display: "none" }}
                onChange={handleInputChange}
              />
            </div>
          )}

          <div className="separation-quality-bar">
            <span className="separation-quality-label">
              {messages.upload.qualityLabel}
            </span>
            <div className="quality-seg-group" role="group" aria-label={messages.upload.qualityLabel}>
              {(
                [
                  { id: "htdemucs_6s", label: messages.upload.engineHtdemucs },
                  { id: "bs_roformer_sw", label: messages.upload.engineBsRoformer },
                ] as Array<{ id: SeparationEngineId; label: string }>
              ).map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  aria-pressed={separationEngine === opt.id}
                  className={`quality-seg-btn ${
                    separationEngine === opt.id ? "quality-seg-btn--active" : ""
                  }`}
                  onClick={() => onChangeSeparationEngine(opt.id)}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          </div>
        </>
      ) : (
        <div className="landing-progress-card">
          <div className="landing-track-head">
            <div className="dropzone-icon">
              <FileAudio size={18} strokeWidth={1.5} />
            </div>
            <div className="landing-track-meta">
              <h2 className="landing-track-title">
                {stripExtension(upload!.filename)}
              </h2>
              <span className="section-caption mono-num">
                {formatMinutesSeconds(upload!.metadata.duration_seconds)} ·{" "}
                {messages.upload.separatingTitle}
              </span>
            </div>
          </div>

          <div className="progress-track">
            <div
              className="progress-fill"
              style={{
                width: `${Math.min(100, Math.max(4, job?.progress ?? 8))}%`,
              }}
            />
          </div>

          <div className="landing-progress-foot">
            <span>
              {job ? translateStage(job.stage, messages) : messages.stages.queued}
            </span>
            <span className="mono-num">
              {job ? `${job.progress.toFixed(0)}%` : ""}
            </span>
          </div>

          {job?.status === "failed" && (
            <div className="alert-error" role="alert">
              <strong>{job.error || messages.upload.jobFailedFallback}</strong>
              {job.stderr && (
                <details className="error-details">
                  <summary>{messages.errorBoundary.detailsLabel}</summary>
                  <pre className="stderr-pre">{job.stderr}</pre>
                </details>
              )}
              <div style={{ marginTop: "6px" }}>
                <button
                  type="button"
                  className="btn"
                  onClick={onRetrySeparation}
                >
                  <RefreshCw size={13} strokeWidth={1.5} />
                  {messages.upload.retrySeparation}
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {uploadError && (
        <div className="alert-error" role="alert">
          <strong>{messages.upload.uploadFailed}</strong>
          <span>{uploadError}</span>
        </div>
      )}
    </section>
  );
}
