import {
  createContext,
  createElement,
  useCallback,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";
import type {
  BundleQuality,
  CpuThreadPreset,
  SeparationEngineId,
} from "../types/api";

export type ThemeMode = "light" | "dark" | "system";
export type ResolvedTheme = "light" | "dark";

export interface UserSettings {
  theme: ThemeMode;
  scoreZoom: number;
  cpuThreadPreset: CpuThreadPreset;
  separationEngine: SeparationEngineId;
  separationEngineCustomized: boolean;
  autoGenerateScore: boolean;
  defaultBundleQuality: BundleQuality;
}

export const SETTINGS_STORAGE_KEY = "lamina.settings.v1";

export const DEFAULT_USER_SETTINGS: UserSettings = {
  theme: "system",
  scoreZoom: 100,
  cpuThreadPreset: "auto_75",
  separationEngine: "htdemucs_6s",
  separationEngineCustomized: false,
  autoGenerateScore: true,
  defaultBundleQuality: "compact",
};

function sanitizeSettings(raw: unknown): UserSettings {
  if (!raw || typeof raw !== "object") {
    return { ...DEFAULT_USER_SETTINGS };
  }
  const obj = raw as Record<string, unknown>;
  const theme: ThemeMode =
    obj.theme === "light" || obj.theme === "dark" || obj.theme === "system"
      ? obj.theme
      : DEFAULT_USER_SETTINGS.theme;
  const scoreZoom =
    typeof obj.scoreZoom === "number" && Number.isFinite(obj.scoreZoom)
      ? Math.min(130, Math.max(80, Math.round(obj.scoreZoom)))
      : DEFAULT_USER_SETTINGS.scoreZoom;
  const cpuThreadPreset: CpuThreadPreset =
    obj.cpuThreadPreset === "auto_75" ||
    obj.cpuThreadPreset === "quiet_50" ||
    obj.cpuThreadPreset === "max_100"
      ? obj.cpuThreadPreset
      : DEFAULT_USER_SETTINGS.cpuThreadPreset;
  const separationEngine: SeparationEngineId =
    obj.separationEngine === "htdemucs_6s" ||
    obj.separationEngine === "bs_roformer_sw" ||
    obj.separationEngine === "roformer_hybrid"
      ? obj.separationEngine
      : DEFAULT_USER_SETTINGS.separationEngine;
  const separationEngineCustomized =
    typeof obj.separationEngineCustomized === "boolean"
      ? obj.separationEngineCustomized
      : DEFAULT_USER_SETTINGS.separationEngineCustomized;
  const autoGenerateScore =
    typeof obj.autoGenerateScore === "boolean"
      ? obj.autoGenerateScore
      : DEFAULT_USER_SETTINGS.autoGenerateScore;
  const defaultBundleQuality: BundleQuality =
    obj.defaultBundleQuality === "compact" || obj.defaultBundleQuality === "high"
      ? obj.defaultBundleQuality
      : DEFAULT_USER_SETTINGS.defaultBundleQuality;

  return {
    theme,
    scoreZoom,
    cpuThreadPreset,
    separationEngine,
    separationEngineCustomized,
    autoGenerateScore,
    defaultBundleQuality,
  };
}

function loadInitialSettings(): UserSettings {
  try {
    const stored = window.localStorage.getItem(SETTINGS_STORAGE_KEY);
    if (!stored) return { ...DEFAULT_USER_SETTINGS };
    return sanitizeSettings(JSON.parse(stored));
  } catch {
    return { ...DEFAULT_USER_SETTINGS };
  }
}

function getSystemDark(): boolean {
  try {
    return (
      typeof window !== "undefined" &&
      Boolean(window.matchMedia?.("(prefers-color-scheme: dark)").matches)
    );
  } catch {
    return false;
  }
}

interface SettingsContextValue {
  settings: UserSettings;
  resolvedTheme: ResolvedTheme;
  updateSettings: (patch: Partial<UserSettings>) => void;
  resetSettings: () => void;
}

const SettingsContext = createContext<SettingsContextValue | null>(null);

export function SettingsProvider({ children }: { children: ReactNode }) {
  const [settings, setSettings] = useState<UserSettings>(loadInitialSettings);
  const [systemDark, setSystemDark] = useState<boolean>(getSystemDark);

  useEffect(() => {
    const mq = window.matchMedia?.("(prefers-color-scheme: dark)");
    if (!mq) return;
    const onChange = (e: MediaQueryListEvent) => {
      setSystemDark(e.matches);
    };
    setSystemDark(mq.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  const resolvedTheme: ResolvedTheme =
    settings.theme === "dark" || (settings.theme === "system" && systemDark)
      ? "dark"
      : "light";

  useEffect(() => {
    document.documentElement.dataset.theme = resolvedTheme;
  }, [resolvedTheme]);

  useEffect(() => {
    try {
      window.localStorage.setItem(SETTINGS_STORAGE_KEY, JSON.stringify(settings));
    } catch {
      // Ignore storage quota errors cleanly
    }
  }, [settings]);

  const updateSettings = useCallback((patch: Partial<UserSettings>) => {
    setSettings((prev) => sanitizeSettings({ ...prev, ...patch }));
  }, []);

  const resetSettings = useCallback(() => {
    setSettings({ ...DEFAULT_USER_SETTINGS });
  }, []);

  return createElement(
    SettingsContext.Provider,
    {
      value: {
        settings,
        resolvedTheme,
        updateSettings,
        resetSettings,
      },
    },
    children,
  );
}

export function useSettings(): SettingsContextValue {
  const ctx = useContext(SettingsContext);
  if (!ctx) {
    throw new Error("useSettings must be used inside SettingsProvider");
  }
  return ctx;
}
