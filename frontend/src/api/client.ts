import type {
  AlphaTexResponse,
  AudioExportFormat,
  CatalogAlbumDetailResponse,
  CatalogArtistDetailResponse,
  CatalogFilter,
  CatalogImportRequest,
  CatalogSearchResponse,
  CatalogSuggestionsResponse,
  EngineInfo,
  ExportMixRequest,
  HealthResponse,
  JobCreateRequest,
  JobRecord,
  LibraryDeleteResponse,
  LibraryListResponse,
  LibraryOpenResponse,
  MidiEngineInfo,
  MidiNotesPatchResponse,
  MidiNotesResponse,
  MidiTrackName,
  NoteEventDto,
  SeparationEngineId,
  StemName,
  TrackEnrichmentResponse,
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

export async function fetchMidiEngines(): Promise<MidiEngineInfo[]> {
  const res = await fetch("/api/midi/engines");
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as MidiEngineInfo[];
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

export async function cancelJob(jobId: string): Promise<JobRecord> {
  const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, {
    method: "POST",
  });
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as JobRecord;
}

export async function prioritizeJob(jobId: string): Promise<JobRecord> {
  const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/prioritize`, {
    method: "POST",
  });
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as JobRecord;
}

export function getOriginalAudioUrl(sha256: string): string {
  return `/api/audio/${encodeURIComponent(sha256)}/original`;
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

export async function fetchMidiNotes(jobId: string): Promise<MidiNotesResponse> {
  const res = await fetch(`/api/midi/${encodeURIComponent(jobId)}/notes`);
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as MidiNotesResponse;
}

export async function fetchAlphaTex(
  jobId: string,
  track: MidiTrackName,
): Promise<AlphaTexResponse> {
  const res = await fetch(
    `/api/midi/${encodeURIComponent(jobId)}/alphatex?track=${encodeURIComponent(track)}`,
  );
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as AlphaTexResponse;
}

export async function patchMidiNotes(
  jobId: string,
  tracks: Partial<Record<MidiTrackName, NoteEventDto[]>>,
): Promise<MidiNotesPatchResponse> {
  const res = await fetch(`/api/midi/${encodeURIComponent(jobId)}/notes`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ tracks }),
  });
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as MidiNotesPatchResponse;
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

export async function fetchCatalogSuggestions(
  query: string,
  country = "US",
): Promise<CatalogSuggestionsResponse> {
  const res = await fetch(
    `/api/catalog/suggestions?q=${encodeURIComponent(query)}&country=${encodeURIComponent(country)}`,
  );
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as CatalogSuggestionsResponse;
}

export async function searchCatalog(
  query: string,
  filter: CatalogFilter,
  country = "US",
): Promise<CatalogSearchResponse> {
  const res = await fetch(
    `/api/catalog/search?q=${encodeURIComponent(query)}&filter=${encodeURIComponent(filter)}&country=${encodeURIComponent(country)}`,
  );
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as CatalogSearchResponse;
}

export async function fetchCatalogAlbum(
  browseId: string,
  country = "US",
): Promise<CatalogAlbumDetailResponse> {
  const res = await fetch(
    `/api/catalog/album/${encodeURIComponent(browseId)}?country=${encodeURIComponent(country)}`,
  );
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as CatalogAlbumDetailResponse;
}

export async function fetchCatalogArtist(
  browseId: string,
  country = "US",
): Promise<CatalogArtistDetailResponse> {
  const res = await fetch(
    `/api/catalog/artist/${encodeURIComponent(browseId)}?country=${encodeURIComponent(country)}`,
  );
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as CatalogArtistDetailResponse;
}

export async function importCatalogTrack(
  payload: CatalogImportRequest,
): Promise<UploadResponse> {
  const res = await fetch("/api/catalog/import", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as UploadResponse;
}

export async function fetchTrackEnrichment(
  sha256: string,
): Promise<TrackEnrichmentResponse> {
  const res = await fetch(
    `/api/catalog/enrichment/${encodeURIComponent(sha256)}`,
  );
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as TrackEnrichmentResponse;
}

export async function fetchLibrary(): Promise<LibraryListResponse> {
  const res = await fetch("/api/library");
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as LibraryListResponse;
}

export async function openLibraryTrack(
  sha256: string,
): Promise<LibraryOpenResponse> {
  const res = await fetch(`/api/library/${encodeURIComponent(sha256)}/open`, {
    method: "POST",
  });
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as LibraryOpenResponse;
}

export async function deleteLibraryTrack(
  sha256: string,
): Promise<LibraryDeleteResponse> {
  const res = await fetch(`/api/library/${encodeURIComponent(sha256)}`, {
    method: "DELETE",
  });
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as LibraryDeleteResponse;
}
