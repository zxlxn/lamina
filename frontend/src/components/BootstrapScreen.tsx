import { RefreshCw } from "lucide-react";
import type { BootstrapProgress } from "../desktop/runtime";
import { useI18n } from "../i18n/I18nContext";
import type { Locale } from "../i18n/types";
import { QuarterRestLogo } from "./QuarterRestLogo";

interface BootstrapScreenProps {
  progress: BootstrapProgress;
  logs: string[];
  onRetry: () => void;
}

const LOCALE_OPTIONS: Array<{ id: Locale; label: string }> = [
  { id: "ko", label: "KO" },
  { id: "ja", label: "JA" },
  { id: "en", label: "EN" },
];

export function BootstrapScreen({
  progress,
  logs,
  onRetry,
}: BootstrapScreenProps) {
  const { locale, setLocale, messages } = useI18n();

  const phaseLabel = (() => {
    switch (progress.phase) {
      case "python":
        return messages.bootstrap.phasePython;
      case "pytorch":
        return messages.bootstrap.phasePytorch;
      case "packages":
        return messages.bootstrap.phasePackages;
      case "model":
        return messages.bootstrap.phaseModel;
      case "server":
        return messages.bootstrap.phaseServer;
      case "ready":
        return messages.bootstrap.phaseReady;
      case "error":
        return messages.bootstrap.phaseError;
      default:
        return messages.bootstrap.phasePython;
    }
  })();

  const isError = progress.phase === "error" || Boolean(progress.error);
  const clampedPct = Math.max(0, Math.min(100, Math.round(progress.percent)));
  const combinedLogs =
    logs.length > 0
      ? logs.join("\n")
      : progress.error ?? "";

  return (
    <div className="bootstrap-screen">
      <div className="bootstrap-card glass-window">
        <div className="bootstrap-top-row">
          <div
            className="lang-toggle"
            role="group"
            aria-label="Language switcher"
          >
            {LOCALE_OPTIONS.map((opt) => (
              <button
                key={opt.id}
                type="button"
                className={`lang-btn ${locale === opt.id ? "lang-btn--active" : ""}`}
                onClick={() => setLocale(opt.id)}
              >
                {opt.label}
              </button>
            ))}
          </div>
        </div>

        <div className="bootstrap-brand">
          <QuarterRestLogo size={60} />
          <h1 className="bootstrap-brand-title">Lamina</h1>
          <p className="bootstrap-subtitle">{messages.bootstrap.subtitle}</p>
        </div>

        {!isError ? (
          <div className="bootstrap-progress-section">
            <div className="bootstrap-status-row">
              <div className="bootstrap-status-text">
                <span className="bootstrap-phase">{phaseLabel}</span>
                {progress.detail && (
                  <span className="bootstrap-detail mono-num">
                    {progress.detail}
                  </span>
                )}
              </div>
              <span className="bootstrap-percent mono-num">{clampedPct}%</span>
            </div>

            <div
              className="bootstrap-progress-track"
              role="progressbar"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={clampedPct}
            >
              <div
                className="bootstrap-progress-fill"
                style={{ width: `${clampedPct}%` }}
              />
            </div>

            <p className="bootstrap-hint">{messages.bootstrap.firstRunHint}</p>
          </div>
        ) : (
          <div className="bootstrap-error-section">
            <p className="bootstrap-error-title">
              {messages.bootstrap.errorTitle}
            </p>
            {progress.error && (
              <p className="bootstrap-error-msg">{progress.error}</p>
            )}
            {combinedLogs && (
              <details className="bootstrap-log-details">
                <summary>{messages.bootstrap.logsSummary}</summary>
                <pre className="bootstrap-log-pre mono-num">
                  {combinedLogs}
                </pre>
              </details>
            )}
            <div className="bootstrap-error-actions">
              <button
                type="button"
                className="btn btn--primary"
                onClick={onRetry}
              >
                <RefreshCw size={13} strokeWidth={1.6} />
                <span>{messages.bootstrap.retryBtn}</span>
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
