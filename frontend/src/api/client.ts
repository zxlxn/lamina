import type {
  AudioExportFormat,
  EngineInfo,
  ExportMixRequest,
  HealthResponse,
  JobCreateRequest,
  JobRecord,
  SeparationEngineId,
  StemName,
  UploadResponse,
} from "../types/api";

async function parseErrorDetail(response: Response): Promise<string> {
  const raw = await response.text();
  if (!raw) {
    return `HTTP ${response.status} ${response.statusText}`;
  }
  try {
    const parsed = JSON.parse(raw) as { detail?: unknown };
    if (typeof parsed.detail === "string") {
      return parsed.detail;
    }
    if (parsed.detail !== undefined) {
      return JSON.stringify(parsed.detail);
    }
  } catch {
    // Non-JSON response body: surface raw text directly
  }
  return raw;
}

export async function fetchHealth(): Promise<HealthResponse> {
  const res = await fetch("/api/health");
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as HealthResponse;
}

export async function fetchEngines(): Promise<EngineInfo[]> {
  const res = await fetch("/api/audio/engines");
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as EngineInfo[];
}

export async function uploadAudioFile(file: File): Promise<UploadResponse> {
  const formData = new FormData();
  formData.append("file", file);

  const res = await fetch("/api/uploads", {
    method: "POST",
    body: formData,
  });
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as UploadResponse;
}

export async function createJob(payload: JobCreateRequest): Promise<JobRecord> {
  const res = await fetch("/api/jobs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as JobRecord;
}

export async function fetchJob(jobId: string): Promise<JobRecord> {
  const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}`);
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as JobRecord;
}

export function getStemStreamUrl(
  sha256: string,
  track: StemName,
  engine: SeparationEngineId,
): string {
  return `/api/audio/${encodeURIComponent(sha256)}/stems/${encodeURIComponent(track)}?engine=${encodeURIComponent(engine)}`;
}

export function getStemDownloadUrl(
  sha256: string,
  track: StemName,
  format: AudioExportFormat,
  engine: SeparationEngineId,
): string {
  return `/api/audio/${encodeURIComponent(sha256)}/download/${encodeURIComponent(track)}?format=${encodeURIComponent(format)}&engine=${encodeURIComponent(engine)}`;
}

export function getMidiTrackDownloadUrl(
  sha256: string,
  track: string,
  optionsHash: string,
): string {
  return `/api/midi/${encodeURIComponent(sha256)}/download/${encodeURIComponent(track)}?options_hash=${encodeURIComponent(optionsHash)}`;
}

export function getMidiMultitrackDownloadUrl(
  sha256: string,
  optionsHash: string,
): string {
  return `/api/midi/${encodeURIComponent(sha256)}/download/all-multitrack?options_hash=${encodeURIComponent(optionsHash)}`;
}

export function getDawPackDownloadUrl(
  sha256: string,
  engine: SeparationEngineId,
  optionsHash: string,
): string {
  return `/api/midi/${encodeURIComponent(sha256)}/export-daw-pack?engine=${encodeURIComponent(engine)}&options_hash=${encodeURIComponent(optionsHash)}`;
}

function parseFilenameFromContentDisposition(
  header: string | null,
  fallback: string,
): string {
  if (!header) return fallback;
  const starMatch = /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(header);
  if (starMatch?.[1]) {
    try {
      return decodeURIComponent(starMatch[1].trim());
    } catch {
      // Fall through to plain filename
    }
  }
  const plainMatch = /filename\s*=\s*"([^"]+)"/i.exec(header);
  if (plainMatch?.[1]) {
    return plainMatch[1];
  }
  return fallback;
}

export async function exportCustomMix(
  sha256: string,
  payload: ExportMixRequest,
  fallbackBaseName: string,
): Promise<void> {
  const res = await fetch(
    `/api/audio/${encodeURIComponent(sha256)}/export-mix`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
  );
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }

  const blob = await res.blob();
  const fallbackName = `${fallbackBaseName || "lamina_track"}_custom_MR.${payload.format}`;
  const downloadName = parseFilenameFromContentDisposition(
    res.headers.get("Content-Disposition"),
    fallbackName,
  );

  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = downloadName;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
