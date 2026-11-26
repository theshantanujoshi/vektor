import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  analyzeRun,
  fetchHealth,
  fetchHypotheses,
  fetchPublicSources,
  fetchRunProjection,
  fetchRuns,
  fetchWeaknesses,
  ingestTelemetry,
  seedSyntheticScenario,
  verifyHypothesis,
} from "./client";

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
