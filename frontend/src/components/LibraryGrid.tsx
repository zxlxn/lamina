import { useState } from "react";
import { Music, Pause, Play, Share2, Square, Trash2, Zap } from "lucide-react";
import { resolveApiUrl } from "../desktop/runtime";
import { useI18n } from "../i18n/I18nContext";
import type { LibraryTrackItem } from "../types/api";

interface LibraryGridProps {
  items: LibraryTrackItem[];
  loading: boolean;
  activeSha?: string | null;
  openingSha: string | null;
  deletingSha: string | null;
  busyJobId?: string | null;
  clockMs?: number;
  syncedAtMs?: number;
  onOpenTrack: (sha256: string) => void;
  onDeleteTrack: (sha256: string) => void;
  onPrioritizeJob: (jobId: string) => void;
  onPauseJob?: (jobId: string) => void;
  onResumeJob?: (jobId: string) => void;
  onCancelJob: (jobId: string) => void;
  onExportBundle?: (sha256: string, title: string, artist: string | null) => void;
}

function formatDuration(seconds: number): string {
  const safe = Math.max(0, Math.round(seconds));
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export function LibraryGrid({
  items,
  loading,
  activeSha = null,
  openingSha,
  deletingSha,
  busyJobId = null,
  clockMs = Date.now(),
  syncedAtMs = clockMs,
  onOpenTrack,
  onDeleteTrack,
  onPrioritizeJob,
  onPauseJob,
  onResumeJob,
  onCancelJob,
  onExportBundle,
}: LibraryGridProps) {
  const { messages, format } = useI18n();
  const [failedCovers, setFailedCovers] = useState<Set<string>>(() => new Set());

  const markCoverFailed = (url: string) => {
    setFailedCovers((prev) => {
      if (prev.has(url)) return prev;
      const next = new Set(prev);
      next.add(url);
      return next;
    });
  };

  const formatItemEta = (etaSeconds: number | null): string | null => {
    if (
      etaSeconds === null ||
      etaSeconds === undefined ||
      !Number.isFinite(etaSeconds) ||
      etaSeconds <= 0
    ) {
      return null;
    }
    const drift = Math.max(0, (clockMs - syncedAtMs) / 1000);
    const rounded = Math.max(1, Math.round(etaSeconds - drift));
    if (rounded < 60) {
      return format(messages.workspace.etaSeconds, { sec: rounded });
    }
    const mins = Math.floor(rounded / 60);
    const secs = rounded % 60;
    return format(messages.workspace.etaMinutesSeconds, {
      min: mins,
      sec: secs,
    });
  };

  if (loading && items.length === 0) {
    return <div className="catalog-status">{messages.library.loading}</div>;
  }

  if (items.length === 0) {
    return (
      <div className="library-empty">
        <div className="dropzone-icon">
          <Music size={18} strokeWidth={1.5} />
        </div>
        <p className="dropzone-title">{messages.library.emptyTitle}</p>
        <p className="dropzone-hint">{messages.library.emptyHint}</p>
      </div>
    );
  }

  const openingAny = openingSha !== null;

  return (
    <div className="library-grid">
      {items.map((item) => {
        const resolvedArtworkUrl = item.artwork_url
          ? resolveApiUrl(item.artwork_url)
          : null;
        const coverOk = Boolean(
          resolvedArtworkUrl && !failedCovers.has(resolvedArtworkUrl),
        );
        const isCurrent = activeSha === item.sha256;
        const isOpening = openingSha === item.sha256;
        const isDeleting = deletingSha === item.sha256;
        const jobStatus = item.active_job_status;
        const isRunning = jobStatus === "running";
        const isQueued = jobStatus === "queued";
        const isPaused = jobStatus === "paused";
        const isFailed = jobStatus === "failed";
        const isCancelled = isFailed && item.active_job_stage === "cancelled";
        const jobBusy =
          busyJobId !== null && busyJobId === item.active_job_id;
        const canDelete =
          !isRunning && !isQueued && !isPaused && !isDeleting && !openingAny;

        const runningLabel =
          item.active_job_type === "transcribe_midi"
            ? messages.library.statusTranscribing
            : messages.library.statusSeparating;
        const runningPct = Math.round(item.active_job_progress ?? 0);
        const etaText = isRunning
          ? formatItemEta(item.active_job_eta_seconds)
          : null;

        const queuedLabel =
          item.queue_position && item.queue_position > 0
            ? format(messages.library.statusQueued, {
                pos: item.queue_position,
              })
            : messages.library.statusQueuedSimple;

        const readyComplete = item.has_stems && item.has_midi;

        return (
          <div
            key={item.sha256}
            className={`library-card ${
              isCurrent ? "library-card--current" : ""
            } ${isOpening ? "library-card--opening" : ""}`}
          >
            <div className="library-card-top">
              <div className="library-cover-sm-wrap">
                {coverOk ? (
                  <img
                    src={resolvedArtworkUrl!}
                    alt=""
                    className="library-cover"
                    loading="lazy"
                    referrerPolicy="no-referrer"
                    onError={() => markCoverFailed(resolvedArtworkUrl!)}
                  />
                ) : (
                  <div className="library-cover library-cover-placeholder aurora-placeholder">
                    <Music size={18} strokeWidth={1.5} />
                  </div>
                )}
              </div>

              <div className="library-card-body">
                <div className="library-card-title" title={item.title}>
                  {item.title}
                </div>
                <div
                  className="library-card-sub"
                  title={item.artist ?? undefined}
                >
                  {item.artist || formatDuration(item.duration_seconds)}
                </div>
                <div className="library-card-meta mono-num">
                  <span>{formatDuration(item.duration_seconds)}</span>
                  {item.bpm ? (
                    <span>
                      {" "}
                      · {item.bpm.toFixed(0)} {messages.header.bpmUnit}
                    </span>
                  ) : null}
                  {item.key_label ? <span> · {item.key_label}</span> : null}
                </div>
              </div>

              <button
                type="button"
                className="library-delete-icon-btn"
                title={messages.library.deleteTooltip}
                aria-label={`${item.title} ${messages.library.deleteTooltip}`}
                disabled={!canDelete}
                onClick={() => onDeleteTrack(item.sha256)}
              >
                <Trash2 size={13} strokeWidth={1.5} />
              </button>
            </div>

            {isRunning && (
              <div className="library-job-row">
                <div className="library-job-meta">
                  <span className="library-status-pill library-status-pill--running">
                    {runningLabel}
                  </span>
                  <span className="library-job-eta mono-num">
                    {runningPct}%{etaText ? ` · ${etaText}` : ""}
                  </span>
                </div>
                <div className="library-job-progress-track">
                  <div
                    className="library-job-progress-fill"
                    style={{
                      width: `${Math.min(100, Math.max(4, runningPct))}%`,
                    }}
                  />
                </div>
              </div>
            )}

            {isQueued && (
              <div className="library-job-row">
                <div className="library-job-meta">
                  <span className="library-status-pill library-status-pill--queued">
                    {queuedLabel}
                  </span>
                  <span className="library-job-eta">
                    {item.active_job_type === "transcribe_midi"
                      ? messages.library.statusTranscribing
                      : messages.library.statusSeparating}
                  </span>
                </div>
              </div>
            )}

            {isPaused && (
              <div className="library-job-row">
                <div className="library-job-meta">
                  <span className="library-status-pill library-status-pill--paused">
                    {messages.library.statusPaused}
                  </span>
                  <span className="library-job-eta mono-num">
                    {runningPct}%
                  </span>
                </div>
                <div className="library-job-progress-track">
                  <div
                    className="library-job-progress-fill"
                    style={{
                      width: `${Math.min(100, Math.max(4, runningPct))}%`,
                    }}
                  />
                </div>
              </div>
            )}

            {isFailed && (
              <div className="library-job-row">
                <div className="library-job-meta">
                  <span
                    className="library-status-pill library-status-pill--failed"
                    title={item.active_job_error ?? undefined}
                  >
                    {isCancelled
                      ? messages.library.statusCancelled
                      : messages.library.statusFailed}
                  </span>
                </div>
              </div>
            )}

            {!isRunning && !isQueued && !isPaused && !isFailed && (
              <div className="library-card-badges">
                {readyComplete ? (
                  <span className="library-status-pill library-status-pill--done">
                    {messages.library.statusCompleted}
                  </span>
                ) : (
                  <span
                    className={`library-badge ${
                      item.has_stems ? "library-badge--ready" : ""
                    }`}
                  >
                    {item.has_stems
                      ? messages.library.stemsReadyBadge
                      : messages.library.audioOnlyBadge}
                  </span>
                )}
                {item.has_midi && !readyComplete && (
                  <span className="library-badge library-badge--ready">
                    {messages.library.scoreReadyBadge}
                  </span>
                )}
              </div>
            )}

            <div className="library-card-actions">
              <button
                type="button"
                className="library-action-btn library-action-btn--primary"
                disabled={openingAny || isDeleting}
                onClick={() => onOpenTrack(item.sha256)}
              >
                <Play size={11} strokeWidth={1.75} />
                {isOpening
                  ? messages.library.openingTrack
                  : messages.library.openBtn}
              </button>

              {isQueued && item.active_job_id && (
                <button
                  type="button"
                  className="library-action-btn"
                  disabled={jobBusy}
                  onClick={() => onPrioritizeJob(item.active_job_id!)}
                >
                  <Zap size={11} strokeWidth={1.6} />
                  {messages.library.prioritizeBtn}
                </button>
              )}

              {(isRunning || isQueued) &&
                item.active_job_type === "transcribe_midi" &&
                item.active_job_id &&
                onPauseJob && (
                  <button
                    type="button"
                    className="library-action-btn"
                    disabled={jobBusy}
                    onClick={() => onPauseJob(item.active_job_id!)}
                  >
                    <Pause size={11} strokeWidth={1.6} />
                    {messages.library.pauseBtn}
                  </button>
                )}

              {isPaused && item.active_job_id && onResumeJob && (
                <button
                  type="button"
                  className="library-action-btn library-action-btn--primary"
                  disabled={jobBusy}
                  onClick={() => onResumeJob(item.active_job_id!)}
                >
                  <Play size={11} strokeWidth={1.6} />
                  {messages.library.resumeBtn}
                </button>
              )}

              {(isRunning || isQueued || isPaused) && item.active_job_id && (
                <button
                  type="button"
                  className="library-action-btn library-action-btn--danger"
                  disabled={jobBusy}
                  onClick={() => onCancelJob(item.active_job_id!)}
                >
                  <Square size={10} strokeWidth={1.75} />
                  {messages.library.cancelBtn}
                </button>
              )}

              {item.has_stems && onExportBundle && (() => {
                const canShare =
                  item.has_stems &&
                  item.has_midi &&
                  !isRunning &&
                  !isQueued &&
                  !isPaused;
                return (
                  <button
                    type="button"
                    className="library-action-btn"
                    disabled={!canShare}
                    title={
                      canShare
                        ? messages.bundle.exportTooltip
                        : messages.bundle.exportDisabledTooltip
                    }
                    onClick={() =>
                      onExportBundle(item.sha256, item.title, item.artist)
                    }
                  >
                    <Share2 size={11} strokeWidth={1.5} />
                    {messages.bundle.exportBtn}
                  </button>
                );
              })()}
            </div>
          </div>
        );
      })}
    </div>
  );
}
