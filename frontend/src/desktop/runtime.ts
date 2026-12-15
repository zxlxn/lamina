export type BootstrapPhase =
  | "python"
  | "pytorch"
  | "packages"
  | "model"
  | "server"
  | "ready"
  | "error";

export interface BootstrapProgress {
  phase: BootstrapPhase | string;
  percent: number;
  detail: string;
  log_line: string | null;
  backend_url: string | null;
  error: string | null;
}

export interface BootstrapStatusResponse {
  progress: BootstrapProgress;
  logs: string[];
}

let backendBaseUrl = "";

export function isTauriRuntime(): boolean {
  if (typeof window === "undefined") {
    return false;
  }
  const win = window as unknown as Record<string, unknown>;
  return Boolean(win.__TAURI_INTERNALS__ || win.__TAURI__);
}

export function setBackendBaseUrl(url: string): void {
  backendBaseUrl = url.replace(/\/+$/, "");
}

export function getBackendBaseUrl(): string {
  return backendBaseUrl;
}

export function resolveApiUrl(pathOrUrl: string): string {
  if (!pathOrUrl) {
    return pathOrUrl;
  }
  if (/^https?:\/\//i.test(pathOrUrl) || /^blob:/i.test(pathOrUrl) || /^data:/i.test(pathOrUrl)) {
    return pathOrUrl;
  }
  if (!backendBaseUrl) {
    return pathOrUrl;
  }
  const normalized = pathOrUrl.startsWith("/") ? pathOrUrl : `/${pathOrUrl}`;
  return `${backendBaseUrl}${normalized}`;
}

export async function invokeGetBackendUrl(): Promise<string | null> {
  if (!isTauriRuntime()) {
    return null;
  }
  const { invoke } = await import("@tauri-apps/api/core");
  return await invoke<string | null>("get_backend_url");
}

export async function invokeGetBootstrapStatus(): Promise<BootstrapStatusResponse | null> {
  if (!isTauriRuntime()) {
    return null;
  }
  const { invoke } = await import("@tauri-apps/api/core");
  return await invoke<BootstrapStatusResponse>("get_bootstrap_status");
}

export async function invokeRetryBootstrap(): Promise<void> {
  if (!isTauriRuntime()) {
    return;
  }
  const { invoke } = await import("@tauri-apps/api/core");
  await invoke("retry_bootstrap");
}

export async function listenBootstrapProgress(
  handler: (progress: BootstrapProgress) => void,
): Promise<() => void> {
  if (!isTauriRuntime()) {
    return () => {};
  }
  const { listen } = await import("@tauri-apps/api/event");
  return await listen<BootstrapProgress>("bootstrap:progress", (event) => {
    handler(event.payload);
  });
}
