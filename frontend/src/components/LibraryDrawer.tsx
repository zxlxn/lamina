import { useEffect, useRef, type ChangeEvent } from "react";
import { Upload, X } from "lucide-react";
import { useI18n } from "../i18n/I18nContext";
import type { LibraryTrackItem } from "../types/api";
import { LibraryGrid } from "./LibraryGrid";

interface LibraryDrawerProps {
  open: boolean;
  onClose: () => void;
  items: LibraryTrackItem[];
  loading: boolean;
  activeSha: string | null;
  openingSha: string | null;
  deletingSha: string | null;
  busyJobId: string | null;
  activeJobCount: number;
  clockMs: number;
  syncedAtMs: number;
  onOpenTrack: (sha256: string) => void;
  onDeleteTrack: (sha256: string) => void;
  onPrioritizeJob: (jobId: string) => void;
  onPauseJob?: (jobId: string) => void;
  onResumeJob?: (jobId: string) => void;
  onCancelJob: (jobId: string) => void;
  importingBundle?: boolean;
  onImportBundle?: (file: File) => void;
  onExportBundle?: (sha256: string, title: string, artist: string | null) => void;
}

export function LibraryDrawer({
  open,
  onClose,
  items,
  loading,
  activeSha,
  openingSha,
  deletingSha,
  busyJobId,
  activeJobCount,
  clockMs,
  syncedAtMs,
  onOpenTrack,
  onDeleteTrack,
  onPrioritizeJob,
  onPauseJob,
  onResumeJob,
  onCancelJob,
  importingBundle = false,
  onImportBundle,
  onExportBundle,
}: LibraryDrawerProps) {
  const { messages, format } = useI18n();
  const bundleInputRef = useRef<HTMLInputElement | null>(null);

  const handleBundleInput = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (file && onImportBundle) {
      onImportBundle(file);
    }
  };

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      className="library-drawer-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label={messages.library.drawerTitle}
      onClick={(event) => {
        if (event.target === event.currentTarget) {
          onClose();
        }
      }}
    >
      <aside className="library-drawer glass-window">
        <div className="library-drawer-header">
          <div className="library-drawer-title-group">
            <div className="library-drawer-title-row">
              <h2 className="section-title">{messages.library.drawerTitle}</h2>
              {items.length > 0 && (
                <span className="section-caption mono-num">
                  {format(messages.library.trackCount, { count: items.length })}
                </span>
              )}
            </div>
            {activeJobCount > 0 && (
              <span className="library-drawer-sub mono-num">
                <span className="header-library-dot" aria-hidden="true" />
                {format(messages.library.activeJobsSummary, {
                  count: activeJobCount,
                })}
              </span>
            )}
          </div>

          <div className="library-drawer-actions">
            {onImportBundle && (
              <>
                <button
                  type="button"
                  className="btn library-import-btn"
                  disabled={importingBundle}
                  onClick={() => bundleInputRef.current?.click()}
                >
                  <Upload size={12} strokeWidth={1.5} />
                  <span>
                    {importingBundle
                      ? messages.bundle.importing
                      : messages.bundle.importBtn}
                  </span>
                </button>
                <input
                  ref={bundleInputRef}
                  type="file"
                  accept=".lamina"
                  style={{ display: "none" }}
                  onChange={handleBundleInput}
                />
              </>
            )}
            <button
              type="button"
              className="sidebar-collapse-btn"
              aria-label={messages.library.closeDrawer}
              title={messages.library.closeDrawer}
              onClick={onClose}
            >
              <X size={15} strokeWidth={1.5} />
            </button>
          </div>
        </div>

        <div className="library-drawer-body">
          <LibraryGrid
            items={items}
            loading={loading}
            activeSha={activeSha}
            openingSha={openingSha}
            deletingSha={deletingSha}
            busyJobId={busyJobId}
            clockMs={clockMs}
            syncedAtMs={syncedAtMs}
            onOpenTrack={onOpenTrack}
            onDeleteTrack={onDeleteTrack}
            onPrioritizeJob={onPrioritizeJob}
            onPauseJob={onPauseJob}
            onResumeJob={onResumeJob}
            onCancelJob={onCancelJob}
            onExportBundle={onExportBundle}
          />
        </div>
      </aside>
    </div>
  );
}
