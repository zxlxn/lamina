import { resolveApiUrl } from "../desktop/runtime";
import type {
  AlphaTexResponse,
  AudioExportFormat,
  BundleImportResponse,
  BundleQuality,
  CacheClearResponse,
  CatalogAlbumDetailResponse,
  CatalogArtistDetailResponse,
  CatalogFilter,
  CatalogImportRequest,
  CatalogSearchResponse,
  CatalogSuggestionsResponse,
  CpuThreadPreset,
  EngineInfo,
  ExportMixRequest,
  GuitarTuningOption,
  HealthResponse,
  JobCreateRequest,
  JobRecord,
  LibraryDeleteResponse,
  LibraryListResponse,
  LibraryOpenResponse,
  LibraryTrackItem,
  MidiEngineInfo,
  MidiNotesPatchResponse,
  MidiNotesResponse,
  MidiTrackName,
  MidiTranscriptionResult,
  NoteEventDto,
  SeparationEngineId,
  SeparationResult,
  StemName,
  SystemHardwareResponse,
  TrackAnalysisPatchRequest,
  TrackAnalysisPatchResponse,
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

export { resolveApiUrl };

function normalizeSeparationResult(result: SeparationResult): SeparationResult {
  const stems = { ...result.stems } as SeparationResult["stems"];
  for (const key of Object.keys(stems) as Array<keyof typeof stems>) {
    stems[key] = resolveApiUrl(stems[key]);
  }
  let guitar_stems = result.guitar_stems;
  if (guitar_stems) {
    const nextGuitar = { ...guitar_stems };
    if (nextGuitar.guitar_1) nextGuitar.guitar_1 = resolveApiUrl(nextGuitar.guitar_1);
    if (nextGuitar.guitar_2) nextGuitar.guitar_2 = resolveApiUrl(nextGuitar.guitar_2);
    guitar_stems = nextGuitar;
  }
  return { ...result, stems, guitar_stems };
}

function normalizeMidiResult(
  result: MidiTranscriptionResult,
): MidiTranscriptionResult {
  return {
    ...result,
    multitrack_download_url: resolveApiUrl(result.multitrack_download_url),
    daw_pack_download_url: resolveApiUrl(result.daw_pack_download_url),
    tracks: result.tracks.map((tr) => ({
      ...tr,
      download_url: resolveApiUrl(tr.download_url),
    })),
  };
}

function normalizeJobRecord(job: JobRecord): JobRecord {
  if (!job.result || typeof job.result !== "object") {
    return job;
  }
  if ("stems" in job.result && "peaks" in job.result) {
    return {
      ...job,
      result: normalizeSeparationResult(job.result as SeparationResult),
    };
  }
  if ("tracks" in job.result && "multitrack_download_url" in job.result) {
    return {
      ...job,
      result: normalizeMidiResult(job.result as MidiTranscriptionResult),
    };
  }
  return job;
}

function normalizeEnrichment(
  data: TrackEnrichmentResponse,
): TrackEnrichmentResponse {
  return {
    ...data,
    cover_url: data.cover_url ? resolveApiUrl(data.cover_url) : null,
  };
}

function normalizeLibraryItem(item: LibraryTrackItem): LibraryTrackItem {
  return {
    ...item,
    artwork_url: item.artwork_url ? resolveApiUrl(item.artwork_url) : null,
  };
}

export async function fetchHealth(): Promise<HealthResponse> {
  const res = await fetch(resolveApiUrl("/api/health"));
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as HealthResponse;
}

export async function fetchEngines(): Promise<EngineInfo[]> {
  const res = await fetch(resolveApiUrl("/api/audio/engines"));
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as EngineInfo[];
}

export async function fetchMidiEngines(): Promise<MidiEngineInfo[]> {
  const res = await fetch(resolveApiUrl("/api/midi/engines"));
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as MidiEngineInfo[];
}

export async function uploadAudioFile(file: File): Promise<UploadResponse> {
  const formData = new FormData();
  formData.append("file", file);

  const res = await fetch(resolveApiUrl("/api/uploads"), {
    method: "POST",
    body: formData,
  });
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as UploadResponse;
}

export async function createJob(payload: JobCreateRequest): Promise<JobRecord> {
  const res = await fetch(resolveApiUrl("/api/jobs"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return normalizeJobRecord((await res.json()) as JobRecord);
}

export async function fetchJob(jobId: string): Promise<JobRecord> {
  const res = await fetch(resolveApiUrl(`/api/jobs/${encodeURIComponent(jobId)}`));
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return normalizeJobRecord((await res.json()) as JobRecord);
}

export async function cancelJob(jobId: string): Promise<JobRecord> {
  const res = await fetch(
    resolveApiUrl(`/api/jobs/${encodeURIComponent(jobId)}/cancel`),
    {
      method: "POST",
    },
  );
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return normalizeJobRecord((await res.json()) as JobRecord);
}

export async function prioritizeJob(jobId: string): Promise<JobRecord> {
  const res = await fetch(
    resolveApiUrl(`/api/jobs/${encodeURIComponent(jobId)}/prioritize`),
    {
      method: "POST",
    },
  );
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return normalizeJobRecord((await res.json()) as JobRecord);
}

export async function pauseJob(jobId: string): Promise<JobRecord> {
  const res = await fetch(
    resolveApiUrl(`/api/jobs/${encodeURIComponent(jobId)}/pause`),
    {
      method: "POST",
    },
  );
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return normalizeJobRecord((await res.json()) as JobRecord);
}

export async function resumeJob(jobId: string): Promise<JobRecord> {
  const res = await fetch(
    resolveApiUrl(`/api/jobs/${encodeURIComponent(jobId)}/resume`),
    {
      method: "POST",
    },
  );
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return normalizeJobRecord((await res.json()) as JobRecord);
}

export async function patchTrackAnalysis(
  sha256: string,
  payload: TrackAnalysisPatchRequest,
): Promise<TrackAnalysisPatchResponse> {
  const res = await fetch(
    resolveApiUrl(`/api/tracks/${encodeURIComponent(sha256)}/analysis`),
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
  );
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as TrackAnalysisPatchResponse;
}

export function getOriginalAudioUrl(sha256: string): string {
  return resolveApiUrl(`/api/audio/${encodeURIComponent(sha256)}/original`);
}

export function getStemStreamUrl(
  sha256: string,
  track: StemName,
  engine: SeparationEngineId,
): string {
  return resolveApiUrl(
    `/api/audio/${encodeURIComponent(sha256)}/stems/${encodeURIComponent(track)}?engine=${encodeURIComponent(engine)}`,
  );
}

export function getStemDownloadUrl(
  sha256: string,
  track: string,
  format: AudioExportFormat,
  engine: SeparationEngineId,
): string {
  return resolveApiUrl(
    `/api/audio/${encodeURIComponent(sha256)}/download/${encodeURIComponent(track)}?format=${encodeURIComponent(format)}&engine=${encodeURIComponent(engine)}`,
  );
}

export function getMidiTrackDownloadUrl(
  sha256: string,
  track: string,
  optionsHash: string,
): string {
  return resolveApiUrl(
    `/api/midi/${encodeURIComponent(sha256)}/download/${encodeURIComponent(track)}?options_hash=${encodeURIComponent(optionsHash)}`,
  );
}

export function getMidiMultitrackDownloadUrl(
  sha256: string,
  optionsHash: string,
): string {
  return resolveApiUrl(
    `/api/midi/${encodeURIComponent(sha256)}/download/all-multitrack?options_hash=${encodeURIComponent(optionsHash)}`,
  );
}

export function getDawPackDownloadUrl(
  sha256: string,
  engine: SeparationEngineId,
  optionsHash: string,
): string {
  return resolveApiUrl(
    `/api/midi/${encodeURIComponent(sha256)}/export-daw-pack?engine=${encodeURIComponent(engine)}&options_hash=${encodeURIComponent(optionsHash)}`,
  );
}

export async function fetchMidiNotes(jobId: string): Promise<MidiNotesResponse> {
  const res = await fetch(resolveApiUrl(`/api/midi/${encodeURIComponent(jobId)}/notes`));
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as MidiNotesResponse;
}

export async function fetchAlphaTex(
  jobId: string,
  track: MidiTrackName,
  tuning: GuitarTuningOption = "auto",
): Promise<AlphaTexResponse> {
  const res = await fetch(
    resolveApiUrl(
      `/api/midi/${encodeURIComponent(jobId)}/alphatex?track=${encodeURIComponent(track)}&tuning=${encodeURIComponent(tuning)}`,
    ),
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
  const res = await fetch(resolveApiUrl(`/api/midi/${encodeURIComponent(jobId)}/notes`), {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ tracks }),
  });
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  const data = (await res.json()) as MidiNotesPatchResponse;
  return {
    ...data,
    tracks: data.tracks.map((tr) => ({
      ...tr,
      download_url: resolveApiUrl(tr.download_url),
    })),
  };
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

async function saveBlobFromResponse(
  res: Response,
  fallbackName: string,
): Promise<void> {
  const blob = await res.blob();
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

export async function downloadFileFromApi(
  urlOrPath: string,
  fallbackFilename: string,
): Promise<void> {
  const res = await fetch(resolveApiUrl(urlOrPath));
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  await saveBlobFromResponse(res, fallbackFilename);
}

export async function exportCustomMix(
  sha256: string,
  payload: ExportMixRequest,
  fallbackBaseName: string,
): Promise<void> {
  const res = await fetch(
    resolveApiUrl(`/api/audio/${encodeURIComponent(sha256)}/export-mix`),
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
  );
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }

  const fallbackName = `${fallbackBaseName || "lamina_track"}_custom_MR.${payload.format}`;
  await saveBlobFromResponse(res, fallbackName);
}

export async function fetchCatalogSuggestions(
  query: string,
  country = "US",
): Promise<CatalogSuggestionsResponse> {
  const res = await fetch(
    resolveApiUrl(
      `/api/catalog/suggestions?q=${encodeURIComponent(query)}&country=${encodeURIComponent(country)}`,
    ),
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
    resolveApiUrl(
      `/api/catalog/search?q=${encodeURIComponent(query)}&filter=${encodeURIComponent(filter)}&country=${encodeURIComponent(country)}`,
    ),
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
    resolveApiUrl(
      `/api/catalog/album/${encodeURIComponent(browseId)}?country=${encodeURIComponent(country)}`,
    ),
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
    resolveApiUrl(
      `/api/catalog/artist/${encodeURIComponent(browseId)}?country=${encodeURIComponent(country)}`,
    ),
  );
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as CatalogArtistDetailResponse;
}

export async function importCatalogTrack(
  payload: CatalogImportRequest,
): Promise<UploadResponse> {
  const res = await fetch(resolveApiUrl("/api/catalog/import"), {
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
    resolveApiUrl(`/api/catalog/enrichment/${encodeURIComponent(sha256)}`),
  );
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return normalizeEnrichment((await res.json()) as TrackEnrichmentResponse);
}

export async function fetchLibrary(): Promise<LibraryListResponse> {
  const res = await fetch(resolveApiUrl("/api/library"));
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  const data = (await res.json()) as LibraryListResponse;
  return {
    tracks: data.tracks.map(normalizeLibraryItem),
  };
}

function normalizeLibraryOpen(
  data: LibraryOpenResponse,
): LibraryOpenResponse {
  return {
    ...data,
    separation: data.separation
      ? normalizeSeparationResult(data.separation)
      : null,
    midi_result: data.midi_result
      ? normalizeMidiResult(data.midi_result)
      : null,
    enrichment: data.enrichment ? normalizeEnrichment(data.enrichment) : null,
    active_separation_job: data.active_separation_job
      ? normalizeJobRecord(data.active_separation_job)
      : null,
    active_midi_job: data.active_midi_job
      ? normalizeJobRecord(data.active_midi_job)
      : null,
  };
}

export async function openLibraryTrack(
  sha256: string,
): Promise<LibraryOpenResponse> {
  const res = await fetch(
    resolveApiUrl(`/api/library/${encodeURIComponent(sha256)}/open`),
    {
      method: "POST",
    },
  );
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  const data = (await res.json()) as LibraryOpenResponse;
  return normalizeLibraryOpen(data);
}

export async function deleteLibraryTrack(
  sha256: string,
): Promise<LibraryDeleteResponse> {
  const res = await fetch(
    resolveApiUrl(`/api/library/${encodeURIComponent(sha256)}`),
    {
      method: "DELETE",
    },
  );
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as LibraryDeleteResponse;
}

export function getBundleExportUrl(
  sha256: string,
  quality: BundleQuality = "compact",
): string {
  return resolveApiUrl(
    `/api/library/${encodeURIComponent(sha256)}/export-bundle?quality=${encodeURIComponent(quality)}`,
  );
}

export async function importLaminaBundle(
  file: File,
): Promise<BundleImportResponse> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(resolveApiUrl("/api/library/import-bundle"), {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  const data = (await res.json()) as BundleImportResponse;
  return {
    ...data,
    open_result: normalizeLibraryOpen(data.open_result),
  };
}

export async function fetchSystemHardware(): Promise<SystemHardwareResponse> {
  const res = await fetch(resolveApiUrl("/api/system/hardware"));
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as SystemHardwareResponse;
}

export async function patchSystemSettings(
  cpu_thread_preset: CpuThreadPreset,
): Promise<SystemHardwareResponse> {
  const res = await fetch(resolveApiUrl("/api/system/settings"), {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ cpu_thread_preset }),
  });
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as SystemHardwareResponse;
}

export async function clearSystemCache(
  options?: { pinned_sha256s?: string[]; clear_tracks?: boolean },
): Promise<CacheClearResponse> {
  const res = await fetch(resolveApiUrl("/api/system/cache/clear"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(options ?? {}),
  });
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return (await res.json()) as CacheClearResponse;
}
