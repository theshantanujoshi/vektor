import { lapLabel, readableText } from "./displayLabels";
import { segmentLabel } from "./segmentLabel";
import { useState } from "react";
import { practiceApi, usePracticeAction, usePracticeQuery, usePracticeSessions, type PracticeScope } from "../api/practice";
import type { CoachingHypothesis, RunSummaryDTO } from "../types/vektor";
import { PracticeActionStatus, PracticeError, PracticeLoading } from "./PracticeFeedback";

const verdictLabels: Record<CoachingHypothesis["status"], string> = {
  proposed: "Proposed",
  testing: "Testing",
  supported: "Supported",
  refuted: "Refuted",
  not_executed: "Not executed",
  inconclusive: "Inconclusive",
};

export function PracticeCohorts({ scope, runs }: { scope: PracticeScope; runs: RunSummaryDTO[] }) {
  const [selection, setSelection] = useState("");
  const hypotheses = usePracticeQuery(["hypotheses", scope.comparability_key],
    (signal) => practiceApi.hypotheses(scope.comparability_key, signal));
  const playerRuns = new Set(runs.filter((run) => run.player_id === scope.player_id).map((run) => run.run_id));
  const candidates = (hypotheses.data ?? []).filter((item) => item.baseline_run_ids.some((id) => playerRuns.has(id)));
  const selected = candidates.find((item) => item.hypothesis_id === selection) ?? candidates[0];

  return (
    <section aria-label="Hypothesis cohorts" className="vk-card min-w-0 space-y-3 p-5">
      <h2 className="vk-card-title">Hypothesis cohorts</h2>
      {hypotheses.isLoading && <PracticeLoading label="Loading hypotheses…" />}
      {hypotheses.error && <PracticeError error={hypotheses.error} message="Hypotheses could not be loaded." retry={() => void hypotheses.refetch()} />}
      {hypotheses.isSuccess && candidates.length === 0 && <p className="text-xs text-[var(--text-secondary)]">Analyze a run in this context to generate hypotheses for testing.</p>}
      {selected && (
        <>
          <label className="vk-label">
            Hypothesis
            <select className="vk-select mt-1" value={selected.hypothesis_id} onChange={(event) => setSelection(event.target.value)}>
              {candidates.map((item) => <option key={item.hypothesis_id} value={item.hypothesis_id}>{segmentLabel(item.segment_id)} · {readableText(item.statement)}</option>)}
            </select>
          </label>
          <CohortEditor key={selected.hypothesis_id} scope={scope} hypothesis={selected} runs={runs} />
        </>
      )}
    </section>
  );
}

function CohortEditor({ scope, hypothesis, runs }: {
  scope: PracticeScope;
  hypothesis: CoachingHypothesis;
  runs: RunSummaryDTO[];
}) {
  const hypothesisId = hypothesis.hypothesis_id;
  const cohort = usePracticeQuery(["cohort", hypothesisId], (signal) => practiceApi.cohort(hypothesisId, signal));
  const sessions = usePracticeSessions(scope);
  const staged = usePracticeQuery(["staged", hypothesisId], (signal) => practiceApi.stagedRuns(hypothesisId, signal), !!cohort.data);
  const action = usePracticeAction("cohorts");
  const [selectedSession, setSelectedSession] = useState<string | null>(null);
  const [resetOpen, setResetOpen] = useState(false);
  const [decisionNote, setDecisionNote] = useState("");
  const sessionId = selectedSession ?? cohort.data?.focus_session_id ?? "";
  const status = cohort.data?.hypothesis_status ?? hypothesis.status;
  const finalVerdict = status === "supported" || status === "refuted";
  const retryable = status === "proposed" || status === "not_executed" || status === "inconclusive";
  const inSync = !cohort.data || cohort.data.status_sync === "in_sync";
  const disabled = !cohort.isSuccess || !inSync || action.isPending;
  const currentCohort = cohort.data;
  const linked = Boolean(currentCohort?.session_ids.includes(sessionId));
  const stagedIds = staged.data ?? [];
  const eligibleRuns = runs.filter((run) => run.player_id === scope.player_id
    && run.comparability_key === scope.comparability_key && !run.is_reference
    && run.curation_status !== "excluded" && run.curation_status !== "deleting"
    && !hypothesis.baseline_run_ids.includes(run.run_id));

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-start gap-2">
        <span className="vk-chip vk-chip-neutral">{verdictLabels[status]}</span>
        <p className="min-w-0 flex-1 break-words text-xs leading-relaxed text-[var(--text-secondary)]">{readableText(hypothesis.statement)}</p>
      </div>
      {cohort.isLoading && <PracticeLoading label="Loading cohort…" />}
      {cohort.error && <PracticeError error={cohort.error} message="The cohort could not be loaded." retry={() => void cohort.refetch()} />}
      {currentCohort && !inSync && (
        <div className="vk-inset-flat space-y-2 p-3">
          <p role="status" className="text-sm">{currentCohort.status_sync === "ambiguous_verdict"
            ? `Review the recovered verdict: ${verdictLabels[status]}.`
            : "Cohort changes are syncing."}</p>
          {currentCohort.status_sync === "ambiguous_verdict" && status !== "proposed" && status !== "testing" && (
            <form className="space-y-2" onSubmit={(event) => {
              event.preventDefault();
              action.mutate(async () => {
                await practiceApi.acknowledgeCohort(hypothesisId, decisionNote);
                setDecisionNote("");
                return "Recovered verdict acknowledged.";
              });
            }}>
              <label className="vk-label">Decision note (optional)
                <input className="vk-input mt-1" value={decisionNote} onChange={(event) => setDecisionNote(event.target.value)} disabled={action.isPending} />
              </label>
              <button type="submit" className="vk-btn vk-btn-secondary" disabled={action.isPending}>Acknowledge recovered verdict</button>
            </form>
          )}
          <button type="button" className="vk-btn vk-btn-secondary vk-btn-sm" disabled={action.isPending} onClick={() => void cohort.refetch()}>Refresh cohort</button>
        </div>
      )}
      {cohort.isSuccess && !currentCohort && <p className="text-xs text-[var(--text-secondary)]">No practice cohort has been started for this hypothesis.</p>}
      {cohort.isSuccess && !finalVerdict && (
        <>
          <label className="vk-label">
            Cohort session
            <select className="vk-select mt-1" value={sessionId} onChange={(event) => setSelectedSession(event.target.value)} disabled={disabled || !sessions.isSuccess}>
              <option value="">No session selected</option>
              {sessions.data?.map((session) => <option key={session.session_id} value={session.session_id}>{session.title}{currentCohort?.session_ids.includes(session.session_id) ? " · linked" : ""}</option>)}
              {sessionId && !sessions.data?.some((session) => session.session_id === sessionId) && <option value={sessionId}>Linked session unavailable</option>}
            </select>
          </label>
          {sessions.error && <PracticeError error={sessions.error} message="Sessions could not be loaded for this cohort." retry={() => void sessions.refetch()} />}
          <div className="flex flex-wrap gap-2">
            {retryable && <button type="button" className="vk-btn vk-btn-primary" disabled={disabled} onClick={() => action.mutate(async () => {
              if (currentCohort) await practiceApi.continueCohort(hypothesisId, sessionId || null);
              else await practiceApi.startCohort(hypothesisId, sessionId || null);
              return "Hypothesis is ready for testing.";
            })}>{currentCohort ? "Continue testing" : "Start testing"}</button>}
            {currentCohort && sessionId && (
              <button type="button" className="vk-btn vk-btn-secondary" disabled={disabled} onClick={() => action.mutate(async () => {
                await practiceApi.cohortSession(hypothesisId, sessionId, !linked);
                return linked ? "Session unlinked from the cohort." : "Session linked to the cohort.";
              })}>{linked ? "Unlink session" : "Link session"}</button>
            )}
            {currentCohort && linked && currentCohort.focus_session_id !== sessionId && (
              <button type="button" className="vk-btn vk-btn-secondary" disabled={disabled} onClick={() => action.mutate(async () => {
                await practiceApi.focusCohort(hypothesisId, sessionId);
                return "Cohort focused on the selected session.";
              })}>Focus session</button>
            )}
            {currentCohort?.focus_session_id && (
              <button type="button" className="vk-btn vk-btn-secondary" disabled={disabled} onClick={() => action.mutate(async () => {
                await practiceApi.focusCohort(hypothesisId, null);
                setSelectedSession("");
                return "Cohort focus cleared.";
              })}>Clear focus</button>
            )}
            {currentCohort && <button type="button" aria-expanded={resetOpen} className="vk-btn vk-btn-secondary vk-btn-danger" disabled={disabled} onClick={() => setResetOpen(!resetOpen)}>Reset cohort</button>}
          </div>
          {resetOpen && (
            <div className="vk-inset-flat space-y-2 p-3">
              <p className="text-xs text-[var(--text-secondary)]">Return this hypothesis to Proposed and remove cohort sessions, focus, and staged runs?</p>
              <div className="flex flex-wrap gap-2">
                <button type="button" className="vk-btn vk-btn-secondary" disabled={disabled} onClick={() => setResetOpen(false)}>Keep cohort</button>
                <button type="button" className="vk-btn vk-btn-secondary vk-btn-danger" disabled={disabled} onClick={() => action.mutate(async () => {
                  await practiceApi.resetCohort(hypothesisId);
                  setResetOpen(false);
                  setSelectedSession("");
                  return "Cohort reset to Proposed.";
                })}>Confirm reset</button>
              </div>
            </div>
          )}
        </>
      )}
      {currentCohort && (
        <div className="space-y-2 border-t border-[var(--border-subtle)] pt-3">
          {currentCohort.focus_session_id && <p className="text-xs text-[var(--text-secondary)]">
            Focused on {sessions.data?.find((item) => item.session_id === currentCohort.focus_session_id)?.title ?? "the selected session"}.
          </p>}
          {staged.isLoading && <PracticeLoading label="Loading staged runs…" />}
          {staged.error && <PracticeError error={staged.error} message="Staged runs could not be loaded." retry={() => void staged.refetch()} />}
          {staged.isSuccess && (
            <>
              <fieldset className="space-y-1" disabled={disabled || finalVerdict}>
                <legend className="vk-label">Follow-up runs · {stagedIds.length} staged</legend>
                {eligibleRuns.length === 0 && <p className="text-xs text-[var(--text-secondary)]">Import a comparable follow-up run to stage it for verification.</p>}
                {eligibleRuns.map((run) => (
                  <label key={run.run_id} className="vk-label flex min-h-7 items-center gap-2 break-all font-mono">
                    <input type="checkbox" className="vk-checkbox" checked={stagedIds.includes(run.run_id)} onChange={(event) => {
                      const include = event.target.checked;
                      action.mutate(async () => {
                        await practiceApi.stageRun(hypothesisId, run.run_id, include ? "included" : "excluded");
                        return include ? `Staged ${lapLabel(run, runs)}.` : `Unstaged ${lapLabel(run, runs)}.`;
                      });
                    }} />
                    {lapLabel(run, runs)}
                  </label>
                ))}
              </fieldset>
              {status === "testing" && <button type="button" className="vk-btn vk-btn-primary" disabled={disabled || stagedIds.length === 0} onClick={() => action.mutate(async () => {
                const verified = await practiceApi.verifyCohort(hypothesisId);
                return `Verification complete. ${verdictLabels[verified.updated_hypothesis.status]}.`;
              })}>Verify staged runs</button>}
            </>
          )}
        </div>
      )}
      <PracticeActionStatus action={action} />
    </div>
  );
}
