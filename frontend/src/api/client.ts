import type {
  AnalysisResultDTO,
  ApiErrorBody,
  CoachingHypothesis,
  CreateWatchSourcePayload,
  HealthDTO,
  NarrateRequestPayload,
  NarrationRecord,
  NarratorConfigUpdatePayload,
  NarratorStatusDTO,
  OverlayBrief,
  OverlayPinPayload,
  OverlayPrefs,
  OverlayPreviewDTO,
  PublicSourcePolicy,
  RescanResponseDTO,
  RetryReceiptsResponseDTO,
  RunDetailDTO,
  RunListResponseDTO,
  RunProjectionDTO,
  RunSummaryDTO,
  SyntheticSeedResponseDTO,
  UpdateWatchSourcePayload,
  WatcherStatusDTO,
  WatchSourceDTO,
  WeaknessSummaryDTO,
} from "../types/vektor";

export class ApiClientError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details?: Record<string, unknown>;

  constructor(
    status: number,
    code: string,
    message: string,
    details?: Record<string, unknown>,
  ) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  if (!response.ok) {
    let code = `HTTP_${response.status}`;
    let message = response.statusText || "Request failed";
    let details: Record<string, unknown> | undefined;
    try {
      const parsed = (await response.json()) as Partial<ApiErrorBody>;
      if (parsed.error) {
        code = parsed.error.code;
        message = parsed.error.message;
        details = parsed.error.details;
      }
    } catch {
      // Preserve HTTP status fallback if body is non-JSON.
    }
    throw new ApiClientError(response.status, code, message, details);
  }
  return (await response.json()) as T;
}

export function fetchHealth(): Promise<HealthDTO> {
  return requestJson<HealthDTO>("/api/health");
}

export function fetchRuns(comparabilityKey?: string): Promise<RunListResponseDTO> {
  const params = new URLSearchParams();
  if (comparabilityKey) params.set("comparability_key", comparabilityKey);
  const qs = params.toString();
  return requestJson<RunListResponseDTO>(qs ? `/api/runs?${qs}` : "/api/runs");
}

export function fetchRunDetail(runId: string): Promise<RunDetailDTO> {
  return requestJson<RunDetailDTO>(`/api/runs/${encodeURIComponent(runId)}`);
}

export function fetchRunProjection(
  runId: string,
  stepM = 1,
): Promise<RunProjectionDTO> {
  const params = new URLSearchParams({ step_m: String(stepM) });
  return requestJson<RunProjectionDTO>(
    `/api/runs/${encodeURIComponent(runId)}/projection?${params.toString()}`,
  );
}

export function ingestTelemetry(form: {
  file: File;
  playerId: string;
  isReference: boolean;
  mapUid?: string;
  ruleset?: string;
  patch?: string;
}): Promise<RunSummaryDTO> {
  const body = new FormData();
  body.append("file", form.file);
  body.append("player_id", form.playerId || "local_player");
  body.append("is_reference", String(form.isReference));
  if (form.mapUid?.trim()) body.append("map_uid", form.mapUid.trim());
  if (form.ruleset?.trim()) body.append("ruleset", form.ruleset.trim());
  if (form.patch?.trim()) body.append("patch", form.patch.trim());
  return requestJson<RunSummaryDTO>("/api/runs/ingest", { method: "POST", body });
}

export function seedSyntheticScenario(
  scenario:
    | "baseline_suite"
    | "ref_alt_line"
    | "followup_complied"
    | "followup_not_executed"
    | "followup_refuted_line"
    | "route_divergence",
  seed?: number,
): Promise<SyntheticSeedResponseDTO> {
  return requestJson<SyntheticSeedResponseDTO>("/api/runs/synthetic-seed", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ scenario, seed: seed ?? null }),
  });
}

export function analyzeRun(
  runId: string,
  referenceRunIds?: string[],
): Promise<AnalysisResultDTO> {
  return requestJson<AnalysisResultDTO>(
    `/api/runs/${encodeURIComponent(runId)}/analyze`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reference_run_ids: referenceRunIds ?? null }),
    },
  );
}

export function fetchHypotheses(
  comparabilityKey?: string,
): Promise<CoachingHypothesis[]> {
  const qs = comparabilityKey
    ? `?comparability_key=${encodeURIComponent(comparabilityKey)}`
    : "";
  return requestJson<CoachingHypothesis[]>(`/api/hypotheses${qs}`);
}

export function verifyHypothesis(
  hypothesisId: string,
  followupRunIds: string[],
): Promise<CoachingHypothesis> {
  return requestJson<CoachingHypothesis>(
    `/api/hypotheses/${encodeURIComponent(hypothesisId)}/verify`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ followup_run_ids: followupRunIds }),
    },
  );
}

export function fetchWeaknesses(
  comparabilityKey: string,
  playerId = "local_player",
): Promise<WeaknessSummaryDTO> {
  const params = new URLSearchParams({
    comparability_key: comparabilityKey,
    player_id: playerId,
  });
  return requestJson<WeaknessSummaryDTO>(`/api/history/weaknesses?${params.toString()}`);
}

export function fetchPublicSources(): Promise<PublicSourcePolicy[]> {
  return requestJson<PublicSourcePolicy[]>("/api/public-sources");
}

export function fetchWatcherStatus(): Promise<WatcherStatusDTO> {
  return requestJson<WatcherStatusDTO>("/api/watcher/status");
}

export function addWatchSource(payload: CreateWatchSourcePayload): Promise<WatchSourceDTO> {
  return requestJson<WatchSourceDTO>("/api/watcher/sources", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function updateWatchSource(
  sourceId: string,
  payload: UpdateWatchSourcePayload,
): Promise<WatchSourceDTO> {
  return requestJson<WatchSourceDTO>(`/api/watcher/sources/${encodeURIComponent(sourceId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function deleteWatchSource(sourceId: string): Promise<WatcherStatusDTO> {
  return requestJson<WatcherStatusDTO>(`/api/watcher/sources/${encodeURIComponent(sourceId)}`, {
    method: "DELETE",
  });
}

export function pauseWatcher(): Promise<WatcherStatusDTO> {
  return requestJson<WatcherStatusDTO>("/api/watcher/pause", { method: "POST" });
}

export function resumeWatcher(): Promise<WatcherStatusDTO> {
  return requestJson<WatcherStatusDTO>("/api/watcher/resume", { method: "POST" });
}

export function rescanWatcher(): Promise<RescanResponseDTO> {
  return requestJson<RescanResponseDTO>("/api/watcher/rescan", { method: "POST" });
}

export function retryWatcherReceipts(sourcePaths?: string[]): Promise<RetryReceiptsResponseDTO> {
  return requestJson<RetryReceiptsResponseDTO>("/api/watcher/receipts/retry", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source_paths: sourcePaths ?? null }),
  });
}

export function fetchOverlayPrefs(): Promise<OverlayPrefs> {
  return requestJson<OverlayPrefs>("/api/overlay/prefs");
}

export function fetchOverlayBrief(
  mapUid: string,
  ruleset = "standard_no_tas",
  hypothesisId?: string | null,
): Promise<OverlayBrief> {
  const params = new URLSearchParams({ map_uid: mapUid, ruleset });
  if (hypothesisId) {
    params.set("hypothesis_id", hypothesisId);
  }
  return requestJson<OverlayBrief>(`/api/overlay/brief?${params.toString()}`);
}

export function pinOverlayContext(payload: OverlayPinPayload): Promise<OverlayPrefs> {
  return requestJson<OverlayPrefs>("/api/overlay/pin", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function fetchOverlayPreview(
  runId: string,
  hypothesisId?: string | null,
): Promise<OverlayPreviewDTO> {
  const qs = hypothesisId ? `?hypothesis_id=${encodeURIComponent(hypothesisId)}` : "";
  return requestJson<OverlayPreviewDTO>(
    `/api/overlay/preview/${encodeURIComponent(runId)}${qs}`,
  );
}

export function fetchNarratorStatus(): Promise<NarratorStatusDTO> {
  return requestJson<NarratorStatusDTO>("/api/narrator/status");
}

export function updateNarratorConfig(
  payload: NarratorConfigUpdatePayload,
): Promise<NarratorStatusDTO> {
  return requestJson<NarratorStatusDTO>("/api/narrator/config", {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function narrateRun(
  runId: string,
  payload: NarrateRequestPayload = {},
): Promise<NarrationRecord> {
  return requestJson<NarrationRecord>(`/api/runs/${encodeURIComponent(runId)}/narrate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function fetchRunNarrations(runId: string): Promise<NarrationRecord[]> {
  const data = await requestJson<unknown>(`/api/runs/${encodeURIComponent(runId)}/narrations`);
  return Array.isArray(data) ? (data as NarrationRecord[]) : [];
}

export function narrateHypothesis(
  hypothesisId: string,
  payload: NarrateRequestPayload = {},
): Promise<NarrationRecord> {
  return requestJson<NarrationRecord>(
    `/api/hypotheses/${encodeURIComponent(hypothesisId)}/narrate`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
  );
}

export async function fetchHypothesisNarrations(
  hypothesisId: string,
): Promise<NarrationRecord[]> {
  const data = await requestJson<unknown>(
    `/api/hypotheses/${encodeURIComponent(hypothesisId)}/narrations`,
  );
  return Array.isArray(data) ? (data as NarrationRecord[]) : [];
}

export function fetchNarration(narrationId: string): Promise<NarrationRecord> {
  return requestJson<NarrationRecord>(`/api/narrations/${encodeURIComponent(narrationId)}`);
}
