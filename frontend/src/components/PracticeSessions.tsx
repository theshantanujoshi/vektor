import { lapLabel } from "./displayLabels";
import { useState } from "react";
import {
  practiceApi,
  usePracticeAction,
  usePracticeQuery,
  usePracticeSessions,
  type PracticeScope,
  type PracticeSessionDetail,
} from "../api/practice";
import type { RunSummaryDTO } from "../types/vektor";
import { PracticeActionStatus, PracticeError, PracticeLoading } from "./PracticeFeedback";

type SessionAction = ReturnType<typeof usePracticeAction>;

export function PracticeSessions({ scope, runs, selectedSession, onSelectSession }: {
  scope: PracticeScope; runs: RunSummaryDTO[];
  selectedSession?: string; onSelectSession?: (sessionId: string) => void;
}) {
  const sessions = usePracticeSessions(scope);
  const action = usePracticeAction("sessions");
  const [title, setTitle] = useState("");
  const [closeSessionId, setCloseSessionId] = useState("");
  const [sessionSelection, setSessionSelection] = useState("");
  const selectSession = onSelectSession ?? setSessionSelection;
  const available = sessions.data ?? [];
  const openSession = available.find((session) => session.status === "open");
  const closeExisting = !!openSession && closeSessionId === openSession.session_id;
  const active = available.find((session) => session.session_id === (selectedSession ?? sessionSelection)) ?? openSession ?? available[0];
  const sessionId = active?.session_id ?? "";
  const detail = usePracticeQuery(["session", sessionId], (signal) => practiceApi.session(sessionId, signal), !!sessionId);
  const controlsDisabled = action.isPending || !sessions.isSuccess;

  return (
    <section aria-label="Practice sessions" className="vk-card min-w-0 space-y-4 p-5">
      <h2 className="vk-card-title">Sessions</h2>
      {sessions.isLoading && <PracticeLoading label="Loading sessions…" />}
      {sessions.error && <PracticeError error={sessions.error} message="Sessions could not be loaded." retry={() => void sessions.refetch()} />}

      <form
        className="space-y-2"
        onSubmit={(event) => {
          event.preventDefault();
          if (!title.trim()) return;
          action.mutate(async () => {
            const started = await practiceApi.startSession({ ...scope, title: title.trim(), close_existing: closeExisting });
            selectSession(started.session_id);
            setCloseSessionId("");
            setTitle("");
            return `Started ${started.title}.`;
          });
        }}
      >
        <label className="vk-label">
          New session title
          <input className="vk-input mt-1" value={title} onChange={(event) => setTitle(event.target.value)} required disabled={controlsDisabled} />
        </label>
        {openSession && (
          <label className="vk-label flex min-h-7 items-center gap-2">
            <input type="checkbox" className="vk-checkbox" checked={closeExisting} onChange={(event) => setCloseSessionId(event.target.checked ? openSession.session_id : "")} disabled={controlsDisabled} />
            Close the open session when starting a new one
          </label>
        )}
        <div className="flex flex-wrap gap-2">
          <button type="submit" className="vk-btn vk-btn-primary" disabled={controlsDisabled || !title.trim()}>Start session</button>
          <button type="button" className="vk-btn vk-btn-secondary" disabled={controlsDisabled} onClick={() => action.mutate(async () => {
            const imported = await practiceApi.backfill(scope);
            if (!imported) return "No unassigned runs were found.";
            selectSession(imported.session_id);
            return `Grouped unassigned runs in ${imported.title}.`;
          })}>Backfill unassigned runs</button>
        </div>
      </form>

      {sessions.isSuccess && available.length === 0 && <p className="text-xs text-[var(--text-secondary)]">No sessions for this player and track.</p>}
      {available.length > 0 && (
        <label className="vk-label">
          Session
          <select className="vk-select mt-1" value={sessionId} onChange={(event) => { selectSession(event.target.value); action.reset(); }} disabled={action.isPending}>
            {available.map((session) => (
              <option key={session.session_id} value={session.session_id}>{session.title} · {session.status}</option>
            ))}
          </select>
        </label>
      )}
      {detail.isLoading && <PracticeLoading label="Loading session runs…" />}
      {detail.error && <PracticeError error={detail.error} message="This session could not be loaded." retry={() => void detail.refetch()} />}
      {detail.data && (
        <SessionEditor
          key={detail.data.session_id}
          session={detail.data}
          runs={runs}
          action={action}
          onSplit={selectSession}
        />
      )}
      <PracticeActionStatus action={action} />
    </section>
  );
}

function SessionEditor({ session, runs, action, onSplit }: {
  session: PracticeSessionDetail;
  runs: RunSummaryDTO[];
  action: SessionAction;
  onSplit: (sessionId: string) => void;
}) {
  const [renamed, setRenamed] = useState(session.title);
  const [assignment, setAssignment] = useState("");
  const [splitTitle, setSplitTitle] = useState("");
  const [splitIds, setSplitIds] = useState<string[]>([]);
  const available = runs.filter((run) => !run.is_reference && run.curation_status !== "excluded" && run.curation_status !== "deleting" && !session.run_ids.includes(run.run_id));
  const assignedLapLabel = (id: string) => {
    const run = runs.find((item) => item.run_id === id);
    return run ? lapLabel(run, runs) : "Unavailable lap";
  };
  const selected = splitIds.filter((id) => session.run_ids.includes(id));
  const canSplit = selected.length > 0 && selected.length < session.run_ids.length && splitTitle.trim().length > 0;

  return (
    <div className="space-y-4 border-t border-[var(--border-subtle)] pt-4">
      <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => {
        event.preventDefault();
        if (!renamed.trim() || renamed.trim() === session.title) return;
        action.mutate(async () => {
          const updated = await practiceApi.renameSession(session.session_id, renamed.trim());
          return `Renamed session to ${updated.title}.`;
        });
      }}>
        <label className="vk-label min-w-32 flex-1">
          Session title
          <input className="vk-input mt-1" value={renamed} onChange={(event) => setRenamed(event.target.value)} disabled={action.isPending} required />
        </label>
        <button type="submit" className="vk-btn vk-btn-secondary" disabled={action.isPending || !renamed.trim() || renamed.trim() === session.title}>Rename</button>
        {session.status === "open" && (
          <button type="button" className="vk-btn vk-btn-secondary" disabled={action.isPending} onClick={() => action.mutate(async () => {
            await practiceApi.closeSession(session.session_id);
            return "Session closed.";
          })}>Close session</button>
        )}
      </form>

      {available.length > 0 && (
        <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => {
          event.preventDefault();
          if (!assignment) return;
          action.mutate(async () => {
            await practiceApi.assignRun(session.session_id, assignment);
            setAssignment("");
            return "Lap assigned to this session.";
          });
        }}>
          <label className="vk-label min-w-32 flex-1">
            Run to assign
            <select className="vk-select mt-1" value={assignment} onChange={(event) => setAssignment(event.target.value)} disabled={action.isPending}>
              <option value="">Select a run</option>
              {available.map((run) => <option key={run.run_id} value={run.run_id}>{lapLabel(run, runs)}</option>)}
            </select>
          </label>
          <button type="submit" className="vk-btn vk-btn-secondary" disabled={action.isPending || !assignment}>Assign run</button>
        </form>
      )}

      {session.run_ids.length === 0 ? (
        <p className="text-xs text-[var(--text-secondary)]">No runs assigned to this session.</p>
      ) : (
        <div>
          <h3 className="vk-label">Assigned runs</h3>
          <ul className="mt-1 flex flex-wrap gap-1.5" aria-label="Assigned runs">
            {session.run_ids.map((id) => <li key={id} className="vk-chip vk-chip-neutral max-w-full break-all font-mono">{assignedLapLabel(id)}</li>)}
          </ul>
        </div>
      )}

      {session.run_ids.length > 1 && (
        <details className="vk-inset-flat p-3">
          <summary className="min-h-6 cursor-pointer text-xs font-semibold text-[var(--text-primary)]">Split session</summary>
          <form className="mt-2 space-y-2" onSubmit={(event) => {
            event.preventDefault();
            if (!canSplit) return;
            action.mutate(async () => {
              const split = await practiceApi.splitSession(session.session_id, splitTitle.trim(), selected);
              onSplit(split.session_id);
              return `Moved ${selected.length} run${selected.length === 1 ? "" : "s"} to ${split.title}.`;
            });
          }}>
            <fieldset className="space-y-1" disabled={action.isPending}>
              <legend className="vk-label">Runs to move to the new session</legend>
              {session.run_ids.map((id) => (
                <label key={id} className="vk-label flex min-h-7 items-center gap-2 break-all font-mono">
                  <input type="checkbox" className="vk-checkbox" checked={selected.includes(id)} onChange={(event) => {
                    setSplitIds(event.target.checked ? [...selected, id] : selected.filter((item) => item !== id));
                  }} />
                  {assignedLapLabel(id)}
                </label>
              ))}
            </fieldset>
            <label className="vk-label">
              Split session title
              <input className="vk-input mt-1" value={splitTitle} onChange={(event) => setSplitTitle(event.target.value)} disabled={action.isPending} required />
            </label>
            {selected.length === session.run_ids.length && <p className="text-xs text-[var(--text-secondary)]">Leave at least one run in the original session.</p>}
            <button type="submit" className="vk-btn vk-btn-primary" disabled={action.isPending || !canSplit}>Move selected runs</button>
          </form>
        </details>
      )}
    </div>
  );
}
