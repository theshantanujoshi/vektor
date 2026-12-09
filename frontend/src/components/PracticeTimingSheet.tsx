import type { UseQueryResult } from "@tanstack/react-query";
import { ArrowUpRight } from "lucide-react";
import type { PracticeSession, PracticeSessionDetail, Progression } from "../api/practice";
import type { RunSummaryDTO } from "../types/vektor";
import { PracticeError, PracticeLoading } from "./PracticeFeedback";

const seconds = (ms: number) => `${(ms / 1000).toFixed(3)} s`;
const captureDate = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

function eligibility(run: RunSummaryDTO, included: boolean, reportReady: boolean) {
  if (run.curation_status === "deleting") return "Deletion pending";
  if (run.curation_status === "excluded") return "Excluded from practice";
  if (!run.completed) return "Unfinished";
  if (!run.valid_run) {
    const impacts = run.inferred_wall_impact_count ?? 0;
    if (impacts > 0) return `Invalid · ${impacts} inferred wall impact${impacts === 1 ? "" : "s"}`;
    if (run.respawn_count > 0) return `Invalid · ${run.respawn_count} respawn${run.respawn_count === 1 ? "" : "s"}`;
    return "Flagged invalid";
  }
  if (!reportReady) return "Captured";
  return included ? "Counts toward best" : "Outside progression";
}

export function PracticeTimingSheet({ runs, sessions, session, selectSession, detail, report, onReviewRun }: {
  runs: RunSummaryDTO[];
  sessions: PracticeSession[];
  session?: PracticeSession;
  selectSession: (sessionId: string) => void;
  detail: UseQueryResult<PracticeSessionDetail, Error>;
  report?: Progression;
  onReviewRun?: (runId: string) => void;
}) {
  const memberIds = new Set(detail.data?.run_ids);
  const includedIds = new Set(report?.runs.map((run) => run.run_id));
  const recorded = runs.filter((run) => !run.is_reference && (!session || memberIds.has(run.run_id)))
    .sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at) || a.run_id.localeCompare(b.run_id));
  const loaded = !session || detail.isSuccess;

  return (
    <section className="practice-sheet" aria-label="Recorded laps">
      <div className="practice-sheet-head">
        <div>
          <p className="practice-caption">{session ? (session.status === "open" ? "Open session" : "Closed session") : "Capture history"}</p>
          <h2>{session?.title ?? "Recorded laps"}</h2>
        </div>
        {sessions.length > 0 && (
          <select className="vk-select practice-session-select" aria-label="Session to review"
            value={session?.session_id ?? ""} onChange={(event) => selectSession(event.target.value)}>
            <option value="">All captures</option>
            {sessions.map((item) => <option key={item.session_id} value={item.session_id}>{item.title} · {item.status}</option>)}
          </select>
        )}
      </div>
      {session && detail.isLoading && <PracticeLoading label="Loading session laps…" />}
      {session && detail.error && <PracticeError error={detail.error} message="Session laps could not be loaded." retry={() => void detail.refetch()} />}
      {loaded && (
        <>
          <p className="practice-count">{recorded.length} saved {recorded.length === 1 ? "capture" : "captures"}</p>
          {recorded.length === 0 ? (
            <div className="practice-empty">{session ? "This session has no assigned captures." : "No player captures for this track and ruleset."}
              {session && <button type="button" className="practice-text-action" onClick={() => selectSession("")}>View all captures</button>}
            </div>
          ) : (
            <ol aria-label="Laps in capture order" className="practice-laps">
              {recorded.map((run, index) => {
                const when = new Date(run.created_at);
                const time = run.completed ? seconds(run.total_time_ms) : "DNF";
                return (
                  <li key={run.run_id}>
                    <div className="practice-lap-index">
                      <span>Lap {String(index + 1).padStart(2, "0")}</span>
                      <time dateTime={run.created_at}>{Number.isNaN(when.valueOf()) ? run.created_at : captureDate.format(when)}</time>
                    </div>
                    <div className="practice-lap-result">
                      <strong>{time}</strong>
                      <span>{eligibility(run, includedIds.has(run.run_id), !!report)}</span>
                    </div>
                    {onReviewRun && run.curation_status !== "deleting" && (
                      <button type="button" className="practice-review" aria-label={`Review lap ${index + 1}, ${time}`}
                        onClick={() => onReviewRun(run.run_id)}>
                        Review <ArrowUpRight size={14} aria-hidden="true" />
                      </button>
                    )}
                  </li>
                );
              })}
            </ol>
          )}
        </>
      )}
    </section>
  );
}

export function PracticeProgression({ report }: { report: UseQueryResult<Progression, Error> }) {
  const progression = report.data;
  const sessions = new Map(progression?.sessions.map((item) => [item.session_id, item.title]));
  return (
    <section aria-label="Practice progression" className="practice-progression">
      <p className="practice-caption">Track progression</p>
      <h2>Personal best</h2>
      {report.isLoading && <PracticeLoading label="Loading progression…" />}
      {report.error && <PracticeError error={report.error} message="Progression could not be loaded." retry={() => void report.refetch()} />}
      {progression && (
        <>
          <p className="practice-best">{progression.best_time_ms === null ? "—" : seconds(progression.best_time_ms)}</p>
          <p className="practice-count">{progression.runs.length} eligible {progression.runs.length === 1 ? "lap" : "laps"}</p>
          {progression.runs.length === 0 ? (
            <p className="practice-best-empty">A valid finish in practice sets your first best for this track and ruleset.</p>
          ) : (
            <div className="practice-progression-table" tabIndex={0} role="region" aria-label="Progression run times">
              <table>
                <thead><tr><th scope="col">Capture</th><th scope="col">Time</th><th scope="col">Best so far</th></tr></thead>
                <tbody>{[...progression.runs].reverse().map((run) => (
                  <tr key={run.run_id}>
                    <td title={run.run_id}><time dateTime={run.created_at}>{captureDate.format(new Date(run.created_at))}</time>
                      <small>{run.session_id ? sessions.get(run.session_id) ?? run.session_id : "Unassigned"}</small>
                    </td>
                    <td>{seconds(run.total_time_ms)}</td><td>{seconds(run.best_so_far_ms)}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          )}
        </>
      )}
    </section>
  );
}
