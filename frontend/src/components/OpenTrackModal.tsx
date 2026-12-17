import { useEffect, useRef, useState, type ChangeEvent, type DragEvent } from "react";
import { Upload, X } from "lucide-react";
import { useI18n } from "../i18n/I18nContext";
import type { CatalogImportRequest, SeparationEngineId } from "../types/api";
import { CatalogBrowser } from "./CatalogBrowser";

interface OpenTrackModalProps {
  open: boolean;
  onClose: () => void;
  separationEngine: SeparationEngineId;
  onChangeSeparationEngine: (engine: SeparationEngineId) => void;
  onUploadFile: (file: File) => void;
  onImportTrack: (req: CatalogImportRequest) => void;
}

export function OpenTrackModal({
  open,
  onClose,
  separationEngine,
  onChangeSeparationEngine,
  onUploadFile,
  onImportTrack,
}: OpenTrackModalProps) {
  const { messages } = useI18n();
  const [sourceTab, setSourceTab] = useState<"search" | "upload">("search");
  const [dragActive, setDragActive] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const handleFiles = (files: FileList | null) => {
    if (!files || files.length === 0) return;
    onClose();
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

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label={messages.catalog.modalTitle}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="modal-card glass-window">
        <div className="modal-header">
          <div className="modal-header-left">
            <h2 className="section-title">{messages.catalog.modalTitle}</h2>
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

          <button
            type="button"
            className="sidebar-collapse-btn"
            aria-label={messages.catalog.closeModal}
            title={messages.catalog.closeModal}
            onClick={onClose}
          >
            <X size={15} strokeWidth={1.5} />
          </button>
        </div>

        <div className="modal-body">
          {sourceTab === "search" ? (
            <CatalogBrowser
              onImportTrack={(req) => {
                onClose();
                onImportTrack(req);
              }}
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
              <p className="dropzone-title">{messages.upload.dropTitleEmpty}</p>
              <p className="dropzone-hint">{messages.upload.dropSubtitle}</p>
              <p className="section-caption mono-num">
                {messages.upload.formatHint} · .LAMINA
              </p>
              <p className="dropzone-hint">{messages.bundle.dropHint}</p>
              <div style={{ marginTop: "6px" }}>
                <button
                  type="button"
                  className="btn btn--primary"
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
        </div>

        <div className="separation-quality-bar separation-quality-bar--modal">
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
      </div>
    </div>
  );
}
