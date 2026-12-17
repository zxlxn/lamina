import { useEffect, useState } from "react";
import {
  Cpu,
  HardDrive,
  Info,
  Palette,
  RefreshCw,
  RotateCcw,
  Trash2,
  User,
  X,
} from "lucide-react";
import {
  clearSystemCache,
  fetchSystemHardware,
  patchSystemSettings,
} from "../api/client";
import { isTauriRuntime } from "../desktop/runtime";
import { useI18n } from "../i18n/I18nContext";
import type { Locale } from "../i18n/types";
import {
  useSettings,
  type PrimaryInstrument,
  type ThemeMode,
} from "../state/settingsStore";
import type {
  BundleQuality,
  CpuThreadPreset,
  GuitarTuningOption,
  SystemHardwareResponse,
} from "../types/api";

interface SettingsModalProps {
  open: boolean;
  onClose: () => void;
  activeSha?: string | null;
  onCacheCleared?: () => void;
}

type SettingsTab = "profile" | "appearance" | "engine" | "storage" | "about";

const LOCALE_OPTIONS: Array<{ id: Locale; label: string }> = [
  { id: "ko", label: "한국어 (KO)" },
  { id: "ja", label: "日本語 (JA)" },
  { id: "en", label: "English (EN)" },
];

export function SettingsModal({
  open,
  onClose,
  activeSha = null,
  onCacheCleared,
}: SettingsModalProps) {
  const { locale, setLocale, messages, format } = useI18n();
  const { settings, updateSettings, resetSettings } = useSettings();
  const [activeTab, setActiveTab] = useState<SettingsTab>("profile");

  const [hardware, setHardware] = useState<SystemHardwareResponse | null>(null);
  const [hwError, setHwError] = useState<string | null>(null);
  const [savingPreset, setSavingPreset] = useState(false);
  const [clearingCache, setClearingCache] = useState(false);
  const [cacheNotice, setCacheNotice] = useState<string | null>(null);

  const [checkingUpdate, setCheckingUpdate] = useState(false);
  const [updateMsg, setUpdateMsg] = useState<string | null>(null);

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

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setHwError(null);
    fetchSystemHardware()
      .then((res) => {
        if (!cancelled) {
          setHardware(res);
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setHwError(err instanceof Error ? err.message : String(err));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [open]);

  if (!open) return null;

  const instrumentOptions: Array<{ id: PrimaryInstrument; label: string }> = [
    { id: "guitar", label: messages.stems.guitar },
    { id: "bass", label: messages.stems.bass },
    { id: "drums", label: messages.stems.drums },
    { id: "piano", label: messages.stems.piano },
    { id: "vocals", label: messages.stems.vocals },
  ];

  const handlePresetChange = async (preset: CpuThreadPreset) => {
    updateSettings({ cpuThreadPreset: preset });
    setSavingPreset(true);
    setHwError(null);
    try {
      const updated = await patchSystemSettings(preset);
      setHardware(updated);
    } catch (err: unknown) {
      setHwError(err instanceof Error ? err.message : String(err));
    } finally {
      setSavingPreset(false);
    }
  };

  const handleClearCache = async () => {
    setClearingCache(true);
    setCacheNotice(null);
    setHwError(null);
    try {
      const res = await clearSystemCache({
        pinned_sha256s: activeSha ? [activeSha] : [],
        clear_tracks: false,
      });
      setCacheNotice(
        format(messages.settings.clearedCacheNotice, {
          mb: res.freed_mb.toFixed(2),
        }),
      );
      const refreshed = await fetchSystemHardware();
      setHardware(refreshed);
      onCacheCleared?.();
    } catch (err: unknown) {
      setHwError(err instanceof Error ? err.message : String(err));
    } finally {
      setClearingCache(false);
    }
  };

  const handleCheckUpdates = async () => {
    if (!isTauriRuntime()) {
      setUpdateMsg(messages.settings.updateWebHint);
      return;
    }
    setCheckingUpdate(true);
    setUpdateMsg(null);
    try {
      const { check } = await import("@tauri-apps/plugin-updater");
      const found = await check();
      if (found) {
        setUpdateMsg(
          format(messages.settings.updateAvailable, { version: found.version }),
        );
        await found.close().catch(() => {});
      } else {
        setUpdateMsg(
          format(messages.settings.upToDate, {
            version: hardware?.app_version || "1.1.0",
          }),
        );
      }
    } catch (err: unknown) {
      setUpdateMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setCheckingUpdate(false);
    }
  };

  const navItems: Array<{
    id: SettingsTab;
    label: string;
    icon: typeof User;
  }> = [
    { id: "profile", label: messages.settings.tabProfile, icon: User },
    { id: "appearance", label: messages.settings.tabAppearance, icon: Palette },
    { id: "engine", label: messages.settings.tabEngine, icon: Cpu },
    { id: "storage", label: messages.settings.tabStorage, icon: HardDrive },
    { id: "about", label: messages.settings.tabAbout, icon: Info },
  ];

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label={messages.settings.title}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="settings-modal-card glass-window">
        <div className="modal-header">
          <h2 className="section-title">{messages.settings.title}</h2>
          <button
            type="button"
            className="sidebar-collapse-btn"
            aria-label={messages.settings.closeBtn}
            title={messages.settings.closeBtn}
            onClick={onClose}
          >
            <X size={15} strokeWidth={1.5} />
          </button>
        </div>

        <div className="settings-layout">
          <nav className="settings-nav" aria-label={messages.settings.title}>
            {navItems.map((item) => {
              const Icon = item.icon;
              return (
                <button
                  key={item.id}
                  type="button"
                  className={`settings-nav-btn ${
                    activeTab === item.id ? "settings-nav-btn--active" : ""
                  }`}
                  onClick={() => setActiveTab(item.id)}
                >
                  <Icon size={14} strokeWidth={1.5} />
                  <span>{item.label}</span>
                </button>
              );
            })}
          </nav>

          <div className="settings-panel">
            {activeTab === "profile" && (
              <>
                <h3 className="settings-section-title">
                  {messages.settings.tabProfile}
                </h3>

                <div className="settings-row">
                  <label
                    className="settings-label"
                    htmlFor="settings-display-name"
                  >
                    {messages.settings.displayNameLabel}
                  </label>
                  <input
                    id="settings-display-name"
                    type="text"
                    className="settings-text-input"
                    maxLength={40}
                    placeholder={messages.settings.displayNamePlaceholder}
                    value={settings.displayName}
                    onChange={(e) =>
                      updateSettings({ displayName: e.target.value })
                    }
                  />
                </div>

                <div className="settings-row">
                  <span className="settings-label">
                    {messages.settings.primaryInstrumentLabel}
                  </span>
                  <div className="settings-seg-group">
                    {instrumentOptions.map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        className={`btn ${
                          settings.primaryInstrument === opt.id
                            ? "btn--active"
                            : ""
                        }`}
                        onClick={() =>
                          updateSettings({ primaryInstrument: opt.id })
                        }
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="settings-row">
                  <label
                    className="settings-label"
                    htmlFor="settings-default-tuning"
                  >
                    {messages.settings.defaultTuningLabel}
                  </label>
                  <select
                    id="settings-default-tuning"
                    className="select-control"
                    value={settings.defaultGuitarTuning}
                    onChange={(e) =>
                      updateSettings({
                        defaultGuitarTuning: e.target
                          .value as GuitarTuningOption,
                      })
                    }
                  >
                    <option value="auto">
                      {messages.settings.tuningAutoOption}
                    </option>
                    <option value="standard">
                      {messages.score.tuningStandard}
                    </option>
                    <option value="eb_standard">
                      {messages.score.tuningEb}
                    </option>
                    <option value="drop_d">{messages.score.tuningDropD}</option>
                  </select>
                </div>

                <label className="settings-row--inline">
                  <div>
                    <div className="settings-label">
                      {messages.settings.leftHandedLabel}
                    </div>
                    <div className="settings-desc">
                      {messages.settings.leftHandedDesc}
                    </div>
                  </div>
                  <input
                    type="checkbox"
                    checked={settings.leftHandedFretboard}
                    onChange={(e) =>
                      updateSettings({
                        leftHandedFretboard: e.target.checked,
                      })
                    }
                  />
                </label>
              </>
            )}

            {activeTab === "appearance" && (
              <>
                <h3 className="settings-section-title">
                  {messages.settings.tabAppearance}
                </h3>

                <div className="settings-row">
                  <span className="settings-label">
                    {messages.settings.themeLabel}
                  </span>
                  <div className="settings-seg-group">
                    {(
                      [
                        { id: "light", label: messages.settings.themeLight },
                        { id: "dark", label: messages.settings.themeDark },
                        { id: "system", label: messages.settings.themeSystem },
                      ] as Array<{ id: ThemeMode; label: string }>
                    ).map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        className={`btn ${
                          settings.theme === opt.id ? "btn--active" : ""
                        }`}
                        onClick={() => updateSettings({ theme: opt.id })}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="settings-row">
                  <span className="settings-label">
                    {messages.settings.languageLabel}
                  </span>
                  <div className="settings-seg-group">
                    {LOCALE_OPTIONS.map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        className={`btn ${locale === opt.id ? "btn--active" : ""}`}
                        onClick={() => setLocale(opt.id)}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="settings-row">
                  <label className="settings-label" htmlFor="settings-zoom-range">
                    {messages.settings.scoreZoomLabel}
                  </label>
                  <div className="settings-zoom-row">
                    <input
                      id="settings-zoom-range"
                      type="range"
                      className="settings-zoom-slider"
                      min={80}
                      max={130}
                      step={5}
                      value={settings.scoreZoom}
                      onChange={(e) =>
                        updateSettings({ scoreZoom: Number(e.target.value) })
                      }
                    />
                    <span className="mono-num settings-hw-val">
                      {settings.scoreZoom}%
                    </span>
                  </div>
                </div>
              </>
            )}

            {activeTab === "engine" && (
              <>
                <h3 className="settings-section-title">
                  {messages.settings.hardwareHeading}
                </h3>

                {hwError && (
                  <div className="alert-error" role="alert">
                    <span>{hwError}</span>
                  </div>
                )}

                <div className="settings-hardware-card">
                  <div className="settings-hw-item">
                    <span className="settings-hw-key">
                      {messages.settings.acceleratorLabel}
                    </span>
                    <span className="settings-hw-val mono-num">
                      {hardware?.device_label ?? "—"}
                    </span>
                  </div>
                  <div className="settings-hw-item">
                    <span className="settings-hw-key">
                      {messages.settings.gpuLabel}
                    </span>
                    <span className="settings-hw-val">
                      {hardware?.gpu_name ?? "—"}
                    </span>
                  </div>
                  <div className="settings-hw-item">
                    <span className="settings-hw-key">
                      {messages.settings.cpuCoresLabel}
                    </span>
                    <span className="settings-hw-val mono-num">
                      {hardware
                        ? `${hardware.cpu_cores} / ${hardware.cpu_threads}`
                        : "—"}
                    </span>
                  </div>
                </div>

                <div className="settings-row">
                  <span className="settings-label">
                    {messages.settings.cpuPresetLabel}
                  </span>
                  <div className="settings-seg-group">
                    {(
                      [
                        { id: "auto_75", label: messages.settings.cpuPresetAuto },
                        {
                          id: "quiet_50",
                          label: messages.settings.cpuPresetQuiet,
                        },
                        { id: "max_100", label: messages.settings.cpuPresetMax },
                      ] as Array<{ id: CpuThreadPreset; label: string }>
                    ).map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        disabled={savingPreset}
                        className={`btn ${
                          settings.cpuThreadPreset === opt.id
                            ? "btn--active"
                            : ""
                        }`}
                        onClick={() => void handlePresetChange(opt.id)}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>

                <label className="settings-row--inline">
                  <div>
                    <div className="settings-label">
                      {messages.settings.autoScoreLabel}
                    </div>
                    <div className="settings-desc">
                      {messages.settings.autoScoreDesc}
                    </div>
                  </div>
                  <input
                    type="checkbox"
                    checked={settings.autoGenerateScore}
                    onChange={(e) =>
                      updateSettings({ autoGenerateScore: e.target.checked })
                    }
                  />
                </label>
              </>
            )}

            {activeTab === "storage" && (
              <>
                <h3 className="settings-section-title">
                  {messages.settings.tabStorage}
                </h3>

                {hwError && (
                  <div className="alert-error" role="alert">
                    <span>{hwError}</span>
                  </div>
                )}

                <div className="settings-row">
                  <span className="settings-label">
                    {messages.settings.bundleQualityLabel}
                  </span>
                  <div className="settings-seg-group">
                    {(
                      [
                        {
                          id: "compact",
                          label: messages.settings.bundleQualityCompact,
                        },
                        {
                          id: "high",
                          label: messages.settings.bundleQualityHigh,
                        },
                      ] as Array<{ id: BundleQuality; label: string }>
                    ).map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        className={`btn ${
                          settings.defaultBundleQuality === opt.id
                            ? "btn--active"
                            : ""
                        }`}
                        onClick={() =>
                          updateSettings({ defaultBundleQuality: opt.id })
                        }
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="settings-hardware-card">
                  <div className="settings-hw-item">
                    <span className="settings-hw-key">
                      {messages.settings.cacheSizeLabel}
                    </span>
                    <span className="settings-hw-val mono-num">
                      {hardware ? `${hardware.cache_size_mb.toFixed(1)} MB` : "—"}
                    </span>
                  </div>
                  <div className="settings-hw-item">
                    <span className="settings-hw-key">
                      {messages.settings.tempSizeLabel}
                    </span>
                    <span className="settings-hw-val mono-num">
                      {hardware ? `${hardware.temp_size_mb.toFixed(1)} MB` : "—"}
                    </span>
                  </div>
                </div>

                {cacheNotice && (
                  <div className="settings-notice">{cacheNotice}</div>
                )}

                <div className="settings-seg-group">
                  <button
                    type="button"
                    className="btn btn--primary"
                    disabled={clearingCache}
                    onClick={() => void handleClearCache()}
                  >
                    <Trash2 size={13} strokeWidth={1.5} />
                    {clearingCache
                      ? messages.settings.clearingCache
                      : messages.settings.clearTempBtn}
                  </button>
                  <button
                    type="button"
                    className="btn"
                    onClick={() => {
                      resetSettings();
                      void patchSystemSettings("auto_75").then(setHardware).catch(() => {});
                    }}
                  >
                    <RotateCcw size={13} strokeWidth={1.5} />
                    {messages.settings.resetDefaultsBtn}
                  </button>
                </div>
              </>
            )}

            {activeTab === "about" && (
              <>
                <h3 className="settings-section-title">
                  {messages.settings.tabAbout}
                </h3>

                <div className="settings-hardware-card">
                  <div className="settings-hw-item">
                    <span className="settings-hw-key">
                      {messages.settings.versionLabel}
                    </span>
                    <span className="settings-hw-val mono-num">
                      Lamina v{hardware?.app_version ?? "1.1.0"}
                    </span>
                  </div>
                  <div className="settings-hw-item">
                    <span className="settings-hw-key">
                      {messages.settings.acceleratorLabel}
                    </span>
                    <span className="settings-hw-val mono-num">
                      {hardware?.device_label ?? "—"}
                    </span>
                  </div>
                </div>

                {updateMsg && (
                  <div className="settings-notice">{updateMsg}</div>
                )}

                <div>
                  <button
                    type="button"
                    className="btn"
                    disabled={checkingUpdate}
                    onClick={() => void handleCheckUpdates()}
                  >
                    <RefreshCw size={13} strokeWidth={1.5} />
                    {checkingUpdate
                      ? messages.settings.checkingUpdates
                      : messages.settings.checkUpdatesBtn}
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
