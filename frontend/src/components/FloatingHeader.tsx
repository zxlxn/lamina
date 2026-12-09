import { useI18n } from "../i18n/I18nContext";
import type { Locale } from "../i18n/types";
import type { SeparationResult, UploadResponse } from "../types/api";
import { QuarterRestLogo } from "./QuarterRestLogo";

interface FloatingHeaderProps {
  healthStatus: "checking" | "ok" | "error";
  healthError: string | null;
  upload: UploadResponse | null;
  separation: SeparationResult | null;
}

const LOCALE_OPTIONS: Array<{ id: Locale; label: string }> = [
  { id: "ko", label: "KO" },
  { id: "ja", label: "JA" },
  { id: "en", label: "EN" },
];

function formatDuration(seconds: number): string {
  const mins = Math.floor(seconds / 60);
  const secs = seconds % 60;
  return `${String(mins).padStart(2, "0")}:${secs.toFixed(2).padStart(5, "0")}`;
}

export function FloatingHeader({
  healthStatus,
  healthError,
  upload,
  separation,
}: FloatingHeaderProps) {
  const { locale, setLocale, messages } = useI18n();

  const dotClass =
    healthStatus === "ok"
      ? "health-dot health-dot--ok"
      : healthStatus === "error"
        ? "health-dot health-dot--error"
        : "health-dot";

  return (
    <header className="floating-header-wrap">
      <div className="floating-header liquid-glass">
        <div className="brand-group">
          <QuarterRestLogo size={26} />
          <span className="brand-title">Lamina</span>
          <span className="brand-subtitle">{messages.header.studioSubtitle}</span>
        </div>

        <div className="header-meta-group">
          {upload && (
            <div className="meta-pill" title={upload.filename}>
              <span className="meta-pill-name">{upload.filename}</span>
              <span className="mono-num">
                {formatDuration(upload.metadata.duration_seconds)}
              </span>
              <span className="mono-num">
                {upload.metadata.sample_rate} Hz
              </span>
            </div>
          )}

          {separation && (
            <div className="meta-pill">
              <span className="mono-num">
                {separation.bpm.toFixed(0)} {messages.header.bpmUnit}
              </span>
              <span>·</span>
              <span className="mono-num">{separation.key_label}</span>
            </div>
          )}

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

          <div
            className="meta-pill"
            title={healthError ?? "Local FastAPI backend"}
          >
            <span className={dotClass} />
            <span>
              {healthStatus === "ok"
                ? messages.header.engineReady
                : healthStatus === "error"
                  ? messages.header.backendOffline
                  : messages.header.checking}
            </span>
            <span className="mono-num">M3</span>
          </div>
        </div>
      </div>
    </header>
  );
}
