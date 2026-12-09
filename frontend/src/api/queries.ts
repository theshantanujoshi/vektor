import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  addWatchSource,
  analyzeRun,
  deleteWatchSource,
  fetchHealth,
  fetchHypotheses,
  fetchHypothesisNarrations,
  fetchNarratorStatus,
  fetchOverlayPrefs,
  fetchOverlayPreview,
  fetchPublicSources,
  fetchRunNarrations,
  fetchRunProjection,
  fetchRuns,
  fetchWatcherStatus,
  fetchWeaknesses,
  ingestTelemetry,
  narrateHypothesis,
  narrateRun,
  pauseWatcher,
  pinOverlayContext,
  rescanWatcher,
  resumeWatcher,
  retryWatcherReceipts,
  seedSyntheticScenario,
  updateNarratorConfig,
  updateWatchSource,
  verifyHypothesis,
} from "./client";
import type {
  CreateWatchSourcePayload,
  NarrationRecord,
  NarrateRequestPayload,
  NarratorConfigUpdatePayload,
  OverlayPinPayload,
  UpdateWatchSourcePayload,
} from "../types/vektor";

export function useHealth() {
  return useQuery({
    queryKey: ["health"],
    queryFn: fetchHealth,
    staleTime: 30_000,
  });
}

export function useRuns(comparabilityKey?: string) {
  return useQuery({
    queryKey: ["runs", comparabilityKey ?? "all"],
    queryFn: () => fetchRuns(comparabilityKey),
  });
}

export function useProjection(runId: string | null, stepM = 1) {
  return useQuery({
    queryKey: ["projection", runId, stepM],
    queryFn: () => fetchRunProjection(runId!, stepM),
    enabled: Boolean(runId),
  });
}

export function useHypotheses(comparabilityKey?: string) {
  return useQuery({
    queryKey: ["hypotheses", comparabilityKey ?? "all"],
    queryFn: () => fetchHypotheses(comparabilityKey),
  });
}

export function useWeaknesses(comparabilityKey?: string, playerId = "local_player") {
  return useQuery({
    queryKey: ["weaknesses", comparabilityKey, playerId],
    queryFn: () => fetchWeaknesses(comparabilityKey!, playerId),
    enabled: Boolean(comparabilityKey),
  });
}

export function usePublicSources() {
  return useQuery({
    queryKey: ["public-sources"],
    queryFn: fetchPublicSources,
  });
}

export function useIngestMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ingestTelemetry,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["runs"] });
      void qc.invalidateQueries({ queryKey: ["public-sources"] });
      void qc.invalidateQueries({ queryKey: ["practice"] });
    },
  });
}

export function useSeedSyntheticMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      scenario,
      seed,
    }: {
      scenario: Parameters<typeof seedSyntheticScenario>[0];
      seed?: number;
    }) => seedSyntheticScenario(scenario, seed),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["runs"] });
      void qc.invalidateQueries({ queryKey: ["projection"] });
    },
  });
}

export function useAnalyzeMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ runId, referenceRunIds }: { runId: string; referenceRunIds?: string[] }) =>
      analyzeRun(runId, referenceRunIds),
    onSuccess: (_data, vars) => {
      void qc.invalidateQueries({ queryKey: ["runs"] });
      void qc.invalidateQueries({ queryKey: ["projection", vars.runId] });
      void qc.invalidateQueries({ queryKey: ["hypotheses"] });
      void qc.invalidateQueries({ queryKey: ["weaknesses"] });
      void qc.invalidateQueries({ queryKey: ["run-narrations", vars.runId] });
    },
  });
}

export function useVerifyMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      hypothesisId,
      followupRunIds,
    }: {
      hypothesisId: string;
      followupRunIds: string[];
    }) => verifyHypothesis(hypothesisId, followupRunIds),
    onSuccess: (_data, vars) => {
      void qc.invalidateQueries({ queryKey: ["hypotheses"] });
      void qc.invalidateQueries({ queryKey: ["projection"] });
      void qc.invalidateQueries({ queryKey: ["weaknesses"] });
      void qc.invalidateQueries({ queryKey: ["hypothesis-narrations", vars.hypothesisId] });
    },
  });
}

export function useWatcherStatus(pollMs = 2000) {
  return useQuery({
    queryKey: ["watcher-status"],
    queryFn: fetchWatcherStatus,
    refetchInterval: () => {
      if (typeof document !== "undefined" && document.visibilityState !== "visible") {
        return false;
      }
      return pollMs;
    },
  });
}

export function useAddWatchSourceMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: CreateWatchSourcePayload) => addWatchSource(payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["watcher-status"] });
      void qc.invalidateQueries({ queryKey: ["runs"] });
    },
  });
}

export function useUpdateWatchSourceMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      sourceId,
      payload,
    }: {
      sourceId: string;
      payload: UpdateWatchSourcePayload;
    }) => updateWatchSource(sourceId, payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["watcher-status"] });
    },
  });
}

export function useDeleteWatchSourceMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (sourceId: string) => deleteWatchSource(sourceId),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["watcher-status"] });
    },
  });
}

export function usePauseWatcherMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: pauseWatcher,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["watcher-status"] });
    },
  });
}

export function useResumeWatcherMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: resumeWatcher,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["watcher-status"] });
    },
  });
}

export function useRescanWatcherMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: rescanWatcher,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["watcher-status"] });
      void qc.invalidateQueries({ queryKey: ["runs"] });
    },
  });
}

export function useRetryReceiptsMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (sourcePaths?: string[]) => retryWatcherReceipts(sourcePaths),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["watcher-status"] });
      void qc.invalidateQueries({ queryKey: ["runs"] });
    },
  });
}

export function useOverlayPrefs(enabled = true) {
  return useQuery({
    queryKey: ["overlay-prefs"],
    queryFn: fetchOverlayPrefs,
    enabled,
  });
}

export function useOverlayPreview(
  runId: string | null,
  hypothesisId?: string | null,
  enabled = true,
) {
  return useQuery({
    queryKey: ["overlay-preview", runId, hypothesisId ?? "auto"],
    queryFn: () => fetchOverlayPreview(runId!, hypothesisId),
    enabled: enabled && Boolean(runId),
    retry: false,
  });
}

export function usePinOverlayMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: OverlayPinPayload) => pinOverlayContext(payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["overlay-prefs"] });
      void qc.invalidateQueries({ queryKey: ["overlay-preview"] });
    },
  });
}

function hasPendingNarration(items?: NarrationRecord[]): boolean {
  if (!items || items.length === 0) return false;
  return items[0].status === "queued" || items[0].status === "running";
}

export function useNarratorStatus() {
  return useQuery({
    queryKey: ["narrator-status"],
    queryFn: fetchNarratorStatus,
    staleTime: 15_000,
    retry: false,
  });
}

export function useUpdateNarratorConfigMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: NarratorConfigUpdatePayload) => updateNarratorConfig(payload),
    onSuccess: (data) => {
      qc.setQueryData(["narrator-status"], data);
    },
  });
}

export function useRunNarrations(runId: string | null, enabled = true) {
  return useQuery({
    queryKey: ["run-narrations", runId],
    queryFn: () => fetchRunNarrations(runId!),
    enabled: enabled && Boolean(runId),
    retry: false,
    refetchInterval: (query) => (hasPendingNarration(query.state.data) ? 450 : false),
  });
}

export function useNarrateRunMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ runId, payload }: { runId: string; payload?: NarrateRequestPayload }) =>
      narrateRun(runId, payload),
    onSuccess: (rec, vars) => {
      qc.setQueryData<NarrationRecord[]>(["run-narrations", vars.runId], (prev = []) => [
        rec,
        ...prev.filter((x) => x.narration_id !== rec.narration_id),
      ]);
      void qc.invalidateQueries({ queryKey: ["run-narrations", vars.runId] });
      void qc.invalidateQueries({ queryKey: ["narrator-status"] });
    },
  });
}

export function useHypothesesNarrationsMap(hypothesisIds: string[]) {
  const queries = useQueries({
    queries: hypothesisIds.map((hid) => ({
      queryKey: ["hypothesis-narrations", hid],
      queryFn: () => fetchHypothesisNarrations(hid),
      retry: false,
      refetchInterval: (query: { state: { data?: NarrationRecord[] } }) =>
        hasPendingNarration(query.state.data) ? 450 : false,
    })),
  });

  const byId: Record<string, NarrationRecord[]> = {};
  hypothesisIds.forEach((hid, idx) => {
    const data = queries[idx]?.data;
    if (Array.isArray(data) && data.length > 0) {
      byId[hid] = data;
    }
  });
  return byId;
}

export function useNarrateHypothesisMutation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      hypothesisId,
      payload,
    }: {
      hypothesisId: string;
      payload?: NarrateRequestPayload;
    }) => narrateHypothesis(hypothesisId, payload),
    onSuccess: (rec, vars) => {
      qc.setQueryData<NarrationRecord[]>(
        ["hypothesis-narrations", vars.hypothesisId],
        (prev = []) => [rec, ...prev.filter((x) => x.narration_id !== rec.narration_id)],
      );
      void qc.invalidateQueries({ queryKey: ["hypothesis-narrations", vars.hypothesisId] });
      void qc.invalidateQueries({ queryKey: ["narrator-status"] });
    },
  });
}
