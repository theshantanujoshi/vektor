import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiClientError, requestJson } from "./client";
import type { CoachingHypothesis } from "../types/vektor";

export interface PracticeScope {
  player_id: string;
  comparability_key: string;
}

export interface PracticeSession extends PracticeScope {
  session_id: string;
  title: string;
  status: "open" | "closed";
  source: "manual" | "auto_grouped" | "backfill" | "split";
  started_at: string;
  ended_at: string | null;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface PracticeSessionDetail extends PracticeSession {
  run_ids: string[];
}

interface SessionAssignment {
  run_id: string;
  session_id: string;
  comparability_key: string;
  assigned_by: "manual" | "auto" | "backfill" | "cancel_restore" | "split";
  assigned_at: string;
}

export interface RunCuration {
  run_id: string;
  curation_status: "active" | "excluded" | "deleting";
  reason: string | null;
  notes: string | null;
}

interface DeleteOutcome {
  run_id: string;
  tombstone_id: string;
  stage: string;
  deleted: boolean;
  already_deleted: boolean;
  all_requested_files_removed: boolean;
  pin_clear_status: string;
}

export interface PracticeTombstone {
  tombstone_id: string;
  run_id: string;
  comparability_key: string;
  status: "pending" | "active" | "cancelled" | "restored";
  reason: string;
  deleted_at: string;
  pending_stage?: string | null;
}

interface CancelDeleteOutcome {
  cancelled: boolean;
  complete_rollback: boolean;
}

interface RestoreTombstoneOutcome {
  future_ingestion_unblocked: boolean;
  requeue_status: "not_requested" | "pending" | "applied" | "source_missing" | "failed";
}

export interface Progression extends PracticeScope {
  sessions: PracticeSession[];
  runs: {
    run_id: string;
    session_id: string | null;
    created_at: string;
    total_time_ms: number;
    best_so_far_ms: number;
  }[];
  best_time_ms: number | null;
}

export interface PracticeCohort {
  hypothesis_id: string;
  comparability_key: string;
  hypothesis_status: CoachingHypothesis["status"];
  status_sync: "in_sync" | "pending_testing" | "pending_verification" | "verdict_saved" | "ambiguous_verdict";
  focus_session_id: string | null;
  focused_map_uid: string | null;
  session_ids: string[];
}

interface CohortVerification {
  hypothesis_id: string;
  updated_hypothesis: CoachingHypothesis;
  status_sync: "in_sync";
  staged_run_ids: string[];
}

function scopeQuery(scope: PracticeScope) {
  return new URLSearchParams({
    player_id: scope.player_id,
    comparability_key: scope.comparability_key,
  }).toString();
}

const id = encodeURIComponent;

function write<T>(url: string, method: "POST" | "PATCH" | "DELETE", body?: object) {
  return requestJson<T>(url, {
    method,
    ...(body === undefined ? {} : {
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  });
}

export const practiceApi = {
  sessions: (scope: PracticeScope, signal: AbortSignal) =>
    requestJson<PracticeSession[]>(`/api/sessions?${scopeQuery(scope)}`, { signal }),
  session: (sessionId: string, signal: AbortSignal) =>
    requestJson<PracticeSessionDetail>(`/api/sessions/${id(sessionId)}`, { signal }),
  startSession: (payload: PracticeScope & { title: string; close_existing: boolean }) =>
    write<PracticeSession>("/api/sessions", "POST", payload),
  backfill: (scope: PracticeScope) =>
    write<PracticeSession | null>("/api/sessions/backfill", "POST", scope),
  renameSession: (sessionId: string, title: string) =>
    write<PracticeSession>(`/api/sessions/${id(sessionId)}`, "PATCH", { title }),
  closeSession: (sessionId: string) =>
    write<PracticeSession>(`/api/sessions/${id(sessionId)}/close`, "POST"),
  assignRun: (sessionId: string, runId: string) =>
    write<SessionAssignment>(`/api/sessions/${id(sessionId)}/assign`, "POST", { run_id: runId }),
  splitSession: (sessionId: string, title: string, runIds: string[]) =>
    write<PracticeSession>(`/api/sessions/${id(sessionId)}/split`, "POST", { title, run_ids: runIds }),
  curation: (runId: string, signal: AbortSignal) =>
    requestJson<RunCuration | null>(`/api/runs/${id(runId)}/curation`, { signal }),
  excludeRun: (runId: string) => write<RunCuration>(`/api/runs/${id(runId)}/exclude`, "POST", {}),
  restoreRun: (runId: string) => write<RunCuration>(`/api/runs/${id(runId)}/restore`, "POST"),
  setReference: (runId: string, isReference: boolean) =>
    write<{ run_id: string; is_reference: boolean }>(`/api/runs/${id(runId)}/reference`, "POST", {
      is_reference: isReference,
    }),
  deleteRun: (runId: string, options: { force: boolean; delete_source_file: boolean; reason: string }) => {
    const query = new URLSearchParams({
      force: String(options.force),
      delete_source_file: String(options.delete_source_file),
      reason: options.reason,
    });
    return write<DeleteOutcome>(`/api/runs/${id(runId)}?${query}`, "DELETE");
  },
  cancelDelete: (runId: string) =>
    write<CancelDeleteOutcome>(`/api/runs/${id(runId)}/cancel-delete`, "POST"),
  resolveDelete: (runId: string, action: "finalize" | "cancel", reason: string) =>
    write<{ delete_outcome: DeleteOutcome | null; cancel_report: CancelDeleteOutcome | null }>(
      `/api/runs/${id(runId)}/resolve-delete`, "POST", { action, reason }),
  tombstones: (signal: AbortSignal) =>
    requestJson<PracticeTombstone[]>("/api/tombstones?include_restored=true", { signal }),
  allowReimport: (tombstoneId: string, reason: string, requeue: boolean) =>
    write<RestoreTombstoneOutcome>(`/api/tombstones/${id(tombstoneId)}/restore`, "POST", { reason, requeue_watcher: requeue }),
  progression: (scope: PracticeScope, signal: AbortSignal) =>
    requestJson<Progression>(`/api/progression?${scopeQuery(scope)}`, { signal }),
  hypotheses: (key: string, signal: AbortSignal) =>
    requestJson<CoachingHypothesis[]>(`/api/hypotheses?comparability_key=${id(key)}`, { signal }),
  cohort: (hypothesisId: string, signal: AbortSignal) =>
    requestJson<PracticeCohort | null>(`/api/hypotheses/${id(hypothesisId)}/cohort`, { signal }),
  startCohort: (hypothesisId: string, sessionId: string | null) =>
    write<PracticeCohort>(`/api/hypotheses/${id(hypothesisId)}/cohort`, "POST", { session_id: sessionId }),
  continueCohort: (hypothesisId: string, sessionId: string | null) =>
    write<PracticeCohort>(`/api/hypotheses/${id(hypothesisId)}/continue`, "POST", { session_id: sessionId }),
  focusCohort: (hypothesisId: string, sessionId: string | null) =>
    write<PracticeCohort>(`/api/hypotheses/${id(hypothesisId)}/focus`, "POST", { session_id: sessionId }),
  resetCohort: (hypothesisId: string) =>
    write<PracticeCohort>(`/api/hypotheses/${id(hypothesisId)}/reset`, "POST"),
  acknowledgeCohort: (hypothesisId: string, note: string) =>
    write<PracticeCohort>(`/api/hypotheses/${id(hypothesisId)}/cohort/acknowledge`, "POST", { decision_note: note.trim() || null }),
  verifyCohort: (hypothesisId: string) =>
    write<CohortVerification>(`/api/hypotheses/${id(hypothesisId)}/verify-staged`, "POST"),
  stagedRuns: (hypothesisId: string, signal: AbortSignal) =>
    requestJson<string[]>(`/api/hypotheses/${id(hypothesisId)}/staged-runs`, { signal }),
  stageRun: (hypothesisId: string, runId: string, state: "included" | "excluded") =>
    write<PracticeCohort>(`/api/hypotheses/${id(hypothesisId)}/staged-runs`, "POST", { run_id: runId, state }),
  cohortSession: (hypothesisId: string, sessionId: string, attach: boolean) =>
    write<PracticeCohort>(`/api/hypotheses/${id(hypothesisId)}/cohort/sessions/${id(sessionId)}`,
      attach ? "POST" : "DELETE"),
};

export function usePracticeQuery<T>(key: readonly string[], load: (signal: AbortSignal) => Promise<T>, enabled = true) {
  return useQuery({
    queryKey: ["practice", ...key],
    queryFn: ({ signal }) => load(signal),
    enabled,
    retry: false,
  });
}

export function usePracticeSessions(scope: PracticeScope) {
  return usePracticeQuery(["sessions", scope.player_id, scope.comparability_key],
    (signal) => practiceApi.sessions(scope, signal));
}

export function usePracticeAction(affects: "sessions" | "runs" | "cohorts") {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (perform: () => Promise<string>) => perform(),
    retry: false,
    onSettled: async () => {
      const keys = [["practice"]];
      if (affects !== "sessions") {
        keys.push(["hypotheses"], ["projection"], ["weaknesses"], ["overlay-preview"], ["overlay-prefs"]);
      }
      if (affects === "runs") keys.push(["runs"], ["watcher-status"], ["public-sources"]);
      await Promise.all(keys.map((queryKey) => client.invalidateQueries({ queryKey })));
    },
  });
}

export function practiceErrorMessage(error: Error, fallback: string) {
  if (error instanceof ApiClientError) {
    if (error.status === 503) return "Practice storage is temporarily unavailable. Try again when it is ready.";
    if (error.status === 401) return "Your session expired. Sign in again to continue.";
    if (error.status === 403) return "You do not have access to this practice operation.";
    if (error.status === 409 || error.status === 404) return error.message;
  }
  return fallback;
}
