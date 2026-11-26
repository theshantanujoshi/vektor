import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  addWatchSource,
  analyzeRun,
  deleteWatchSource,
  fetchHealth,
  fetchHypotheses,
  fetchOverlayPrefs,
  fetchOverlayPreview,
  fetchPublicSources,
  fetchRunProjection,
  fetchRuns,
  fetchWatcherStatus,
  fetchWeaknesses,
  ingestTelemetry,
  pauseWatcher,
  pinOverlayContext,
  rescanWatcher,
  resumeWatcher,
  retryWatcherReceipts,
  seedSyntheticScenario,
  updateWatchSource,
  verifyHypothesis,
} from "./client";
import type {
  CreateWatchSourcePayload,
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
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["hypotheses"] });
      void qc.invalidateQueries({ queryKey: ["projection"] });
      void qc.invalidateQueries({ queryKey: ["weaknesses"] });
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
