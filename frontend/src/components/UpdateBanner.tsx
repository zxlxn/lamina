import { useEffect, useRef, useState } from "react";
import { Download, RefreshCw, X } from "lucide-react";
import type { Update } from "@tauri-apps/plugin-updater";
import { isTauriRuntime } from "../desktop/runtime";
import { useI18n } from "../i18n/I18nContext";

type UpdaterStatus =
  | "idle"
  | "available"
  | "downloading"
  | "restarting"
  | "error"
  | "dismissed";

export function UpdateBanner() {
  const { messages, format } = useI18n();
  const [status, setStatus] = useState<UpdaterStatus>("idle");
  const [version, setVersion] = useState<string>("");
  const [progressPct, setProgressPct] = useState<number>(0);
  const [errorText, setErrorText] = useState<string | null>(null);
  const updateRef = useRef<Update | null>(null);

  useEffect(() => {
    if (!isTauriRuntime()) {
      return;
    }

    let cancelled = false;
    const timer = window.setTimeout(async () => {
      try {
        const { check } = await import("@tauri-apps/plugin-updater");
        const found = await check();
        if (cancelled) {
          if (found) {
            await found.close().catch(() => {});
          }
          return;
        }
        if (found) {
          updateRef.current = found;
          setVersion(found.version);
          setStatus("available");
        }
      } catch {
        // Optional updater check: silently ignore offline/unconfigured pubkey errors
      }
    }, 1500);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      if (updateRef.current) {
        void updateRef.current.close().catch(() => {});
        updateRef.current = null;
      }
    };
  }, []);

  if (!isTauriRuntime() || status === "idle" || status === "dismissed") {
    return null;
  }

  const handleDismiss = () => {
    setStatus("dismissed");
    if (updateRef.current) {
      void updateRef.current.close().catch(() => {});
      updateRef.current = null;
    }
  };

  const handleInstall = async () => {
    const target = updateRef.current;
    if (!target) {
      return;
    }

    setStatus("downloading");
    setProgressPct(0);
    setErrorText(null);

    let totalBytes = 0;
    let downloadedBytes = 0;

    try {
      await target.downloadAndInstall((event) => {
        if (event.event === "Started") {
          totalBytes = event.data.contentLength ?? 0;
          downloadedBytes = 0;
        } else if (event.event === "Progress") {
          downloadedBytes += event.data.chunkLength;
          if (totalBytes > 0) {
            const pct = Math.min(
              100,
              Math.round((downloadedBytes / totalBytes) * 100),
            );
            setProgressPct(pct);
          }
        } else if (event.event === "Finished") {
          setProgressPct(100);
        }
      });

      setStatus("restarting");
      const { relaunch } = await import("@tauri-apps/plugin-process");
      await relaunch();
    } catch (err) {
      setStatus("error");
      setErrorText(
        err instanceof Error ? err.message : messages.updater.errorMessage,
      );
    }
  };

  return (
    <aside
      className="update-banner glass-window"
      role="status"
      aria-live="polite"
    >
      <div className="update-banner-row">
        <div className="update-banner-info">
          <Download size={14} strokeWidth={1.6} className="update-banner-icon" />
          <span className="update-banner-text">
            {status === "available" &&
              format(messages.updater.availableTitle, { version })}
            {status === "downloading" && messages.updater.downloading}
            {status === "restarting" && messages.updater.restarting}
            {status === "error" && (errorText ?? messages.updater.errorMessage)}
          </span>
        </div>

        <div className="update-banner-actions">
          {status === "available" && (
            <>
              <button
                type="button"
                className="btn btn--primary btn--compact"
                onClick={() => void handleInstall()}
              >
                {messages.updater.updateBtn}
              </button>
              <button
                type="button"
                className="btn btn--compact"
                onClick={handleDismiss}
              >
                {messages.updater.laterBtn}
              </button>
            </>
          )}

          {status === "downloading" && (
            <span className="update-banner-pct mono-num">{progressPct}%</span>
          )}

          {status === "error" && (
            <>
              <button
                type="button"
                className="btn btn--primary btn--compact"
                onClick={() => void handleInstall()}
              >
                <RefreshCw size={12} strokeWidth={1.6} />
                <span>{messages.updater.retryBtn}</span>
              </button>
              <button
                type="button"
                className="btn btn--compact"
                aria-label={messages.updater.laterBtn}
                onClick={handleDismiss}
              >
                <X size={12} strokeWidth={1.6} />
              </button>
            </>
          )}
        </div>
      </div>

      {(status === "downloading" || status === "restarting") && (
        <div className="update-progress-track">
          <div
            className="update-progress-fill"
            style={{
              width: status === "restarting" ? "100%" : `${progressPct}%`,
            }}
          />
        </div>
      )}
    </aside>
  );
}
