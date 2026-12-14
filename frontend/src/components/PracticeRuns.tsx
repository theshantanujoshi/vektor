import { lapLabel } from "./displayLabels";
import { useEffect, useId, useRef, useState } from "react";
import { practiceApi, usePracticeAction, usePracticeQuery } from "../api/practice";
import type { RunSummaryDTO } from "../types/vektor";
import { PracticeActionStatus, PracticeError, PracticeLoading } from "./PracticeFeedback";

type DeleteOptions = Parameters<typeof practiceApi.deleteRun>[1];

export function PracticeRuns({ runs, initialRunId }: { runs: RunSummaryDTO[]; initialRunId?: string }) {
  const [selection, setSelection] = useState(initialRunId ?? "");
  useEffect(() => setSelection(initialRunId ?? ""), [initialRunId]);
  const run = runs.find((item) => item.run_id === selection) ?? runs[0];
  const runId = run?.run_id ?? "";
  const action = usePracticeAction("runs");
  const curation = usePracticeQuery(["curation", runId], (signal) => practiceApi.curation(runId, signal), !!runId);
  const excluded = curation.data?.curation_status === "excluded";
  const deleting = curation.data?.curation_status === "deleting";
  const disabled = action.isPending || !curation.isSuccess;

  return (
    <section aria-label="Run management" className="vk-card min-w-0 space-y-3 p-5">
      <h2 className="vk-card-title">Run management</h2>
      {!run ? <p className="text-xs text-[var(--text-secondary)]">No stored runs for this player and track.</p> : (
        <>
          <label className="vk-label">
            Run to manage
            <select className="vk-select mt-1" value={runId} onChange={(event) => { setSelection(event.target.value); action.reset(); }} disabled={action.isPending}>
              {runs.map((item) => <option key={item.run_id} value={item.run_id}>{lapLabel(item, runs)}</option>)}
            </select>
          </label>
          {curation.isLoading && <PracticeLoading label="Loading run status…" />}
          {curation.error && <PracticeError error={curation.error} message="The run status could not be loaded." retry={() => void curation.refetch()} />}
          <div className="flex flex-wrap gap-2">
            <span className="vk-chip vk-chip-neutral">{run.is_reference ? "Reference run" : "Player run"}</span>
            {curation.isSuccess && <span className={`vk-chip ${excluded || deleting ? "vk-chip-warning" : "vk-chip-success"}`}>
              {deleting ? "Deletion pending" : excluded ? "Excluded from practice" : "Active in repository"}
            </span>}
          </div>
          {deleting ? (
            <button type="button" className="vk-btn vk-btn-secondary" disabled={disabled} onClick={() => action.mutate(() => cancelPending(runId))}>Cancel deletion</button>
          ) : (
            <div className="flex flex-wrap gap-2">
              <button type="button" className="vk-btn vk-btn-secondary" disabled={disabled} onClick={() => action.mutate(async () => {
                if (excluded) {
                  await practiceApi.restoreRun(runId);
                  return "Run restored to practice.";
                }
                await practiceApi.excludeRun(runId);
                return "Run excluded from practice.";
              })}>{excluded ? "Restore to practice" : "Exclude from practice"}</button>
              <button type="button" className="vk-btn vk-btn-secondary" disabled={disabled || excluded} onClick={() => action.mutate(async () => {
                const reference = await practiceApi.setReference(runId, !run.is_reference);
                return reference.is_reference ? "Run marked as a reference." : "Run changed to a player run.";
              })}>{run.is_reference ? "Remove reference" : "Mark as reference"}</button>
              <DeleteRunForm key={runId} runLabel={lapLabel(run)} disabled={disabled} busy={action.isPending} onConfirm={(options, onSuccess) => {
                action.mutate(async () => {
                  const result = await practiceApi.deleteRun(runId, options);
                  if (!result.deleted && !result.already_deleted) return "Deletion is pending. Check deletion history for its status.";
                  if (!result.all_requested_files_removed) return "Run deleted. Some requested files still need attention.";
                  return "Run deleted.";
                }, { onSuccess });
              }} />
            </div>
          )}
        </>
      )}
      <PracticeActionStatus action={action} />
    </section>
  );
}

function DeleteRunForm({ runLabel, disabled, busy, onConfirm }: {
  runLabel: string;
  disabled: boolean;
  busy: boolean;
  onConfirm: (options: DeleteOptions, onSuccess: () => void) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const [force, setForce] = useState(false);
  const [deleteCapture, setDeleteCapture] = useState(false);
  const [reason, setReason] = useState("");
  const trigger = useRef<HTMLButtonElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const headingId = useId();

  useEffect(() => { if (expanded) cancel.current?.focus(); }, [expanded]);

  function close() {
    setExpanded(false);
    setForce(false);
    setDeleteCapture(false);
    setReason("");
    trigger.current?.focus();
  }

  return (
    <>
      <button ref={trigger} type="button" aria-expanded={expanded} className="vk-btn vk-btn-secondary vk-btn-danger" disabled={disabled} onClick={() => expanded ? close() : setExpanded(true)}>Delete run</button>
      {expanded && (
        <form aria-labelledby={headingId} className="vk-inset-flat w-full space-y-2 p-3" onKeyDown={(event) => {
          if (event.key === "Escape" && !busy) {
            event.preventDefault();
            event.stopPropagation();
            close();
          }
        }} onSubmit={(event) => {
          event.preventDefault();
          onConfirm({ force, delete_source_file: deleteCapture, reason: reason.trim() || "deleted_by_operator" }, close);
        }}>
          <h3 id={headingId} className="text-sm font-semibold text-[var(--danger)]">Confirm run deletion</h3>
          <p className="break-words text-xs text-[var(--text-secondary)]">Permanently remove <span className="font-medium">{runLabel}</span> and its stored data. Connected analysis may be invalidated.</p>
          <label className="vk-label">
            Deletion reason (optional)
            <input className="vk-input mt-1" value={reason} disabled={busy} onChange={(event) => setReason(event.target.value)} />
          </label>
          <label className="vk-label flex min-h-7 items-center gap-2">
            <input type="checkbox" className="vk-checkbox" checked={deleteCapture} disabled={busy} onChange={(event) => setDeleteCapture(event.target.checked)} />
            Also delete the original watched capture
          </label>
          <label className="vk-label flex min-h-7 items-center gap-2">
            <input type="checkbox" className="vk-checkbox" checked={force} disabled={busy} onChange={(event) => setForce(event.target.checked)} />
            Proceed if the run is cited by another analysis
          </label>
          <div className="flex flex-wrap gap-2">
            <button ref={cancel} type="button" className="vk-btn vk-btn-secondary" disabled={busy} onClick={close}>Keep run</button>
            <button type="submit" className="vk-btn vk-btn-secondary vk-btn-danger" disabled={disabled}>Confirm delete</button>
          </div>
        </form>
      )}
    </>
  );
}

async function cancelPending(runId: string) {
  const result = await practiceApi.cancelDelete(runId);
  if (!result.cancelled) return "Deletion could not be cancelled.";
  return result.complete_rollback ? "Deletion cancelled." : "Deletion cancelled. Watcher changes need attention.";
}

export function PracticeDeletionHistory() {
  const [reimportId, setReimportId] = useState("");
  const [requeue, setRequeue] = useState(false);
  const tombstones = usePracticeQuery(["tombstones"], practiceApi.tombstones);
  const action = usePracticeAction("runs");
  const visible = tombstones.data ?? [];
  const labels = { pending: "Pending", active: "Deleted", cancelled: "Cancelled", restored: "Reimport allowed" };

  return (
    <section aria-label="Deletion history" className="vk-card min-w-0 space-y-3 p-5">
      <h2 className="vk-card-title">Deletion history</h2>
      {tombstones.isLoading && <PracticeLoading label="Loading deletion history…" />}
      {tombstones.error && <PracticeError error={tombstones.error} message="Deletion history could not be loaded." retry={() => void tombstones.refetch()} />}
      {tombstones.isSuccess && visible.length === 0 && <p className="text-xs text-[var(--text-secondary)]">No deletion records.</p>}
      <ul className="divide-y divide-[var(--border-subtle)]">
        {visible.map((item) => (
          <li key={item.tombstone_id} className="flex flex-wrap items-center justify-between gap-2 py-2">
            <div className="min-w-0">
              <span className="text-xs font-medium">Deleted lap</span>
              <details className="text-xs text-[var(--text-secondary)]"><summary>Capture details</summary><code className="break-all">{item.run_id}</code></details>
              <span className={`vk-chip ml-2 ${item.status === "pending" ? "vk-chip-warning" : "vk-chip-neutral"}`}>{labels[item.status]}</span>
              <p className="break-words text-xs text-[var(--text-secondary)]">
                {item.deleted_at && <time dateTime={item.deleted_at}>{new Date(item.deleted_at).toLocaleString()}</time>}
                {item.deleted_at && item.reason && " · "}{item.reason}
              </p>
              {item.pending_stage && <p className="text-xs text-[var(--text-secondary)]">Stage · {item.pending_stage.replaceAll("_", " ")}</p>}
            </div>
            {item.status === "pending" && item.pending_stage === "reconcile_failed" && <ResolveDeletion runId={item.run_id} action={action} />}
            {item.status === "pending" && !["core_deleted", "source_unlinked", "finalized", "reconcile_failed"].includes(item.pending_stage ?? "") && <button type="button" aria-label={`Cancel deletion for ${item.run_id}`} className="vk-btn vk-btn-secondary vk-btn-sm" disabled={action.isPending} onClick={() => action.mutate(() => cancelPending(item.run_id))}>Cancel deletion</button>}
            {item.status === "active" && reimportId !== item.tombstone_id && (
              <button type="button" aria-label={`Allow reimport for ${item.run_id}`} className="vk-btn vk-btn-secondary vk-btn-sm" disabled={action.isPending} onClick={() => { setReimportId(item.tombstone_id); setRequeue(false); }}>Allow reimport</button>
            )}
            {item.status === "active" && reimportId === item.tombstone_id && (
              <div className="flex w-full flex-wrap items-center gap-2 rounded bg-[var(--bg-well)] p-2">
                <p className="text-xs text-[var(--text-secondary)]">Allow this capture to be imported again?</p>
                <label className="vk-label flex items-center gap-2"><input type="checkbox" className="vk-checkbox" checked={requeue} disabled={action.isPending} onChange={(event) => setRequeue(event.target.checked)} />Requeue the original watched capture</label>
                <button type="button" className="vk-btn vk-btn-secondary vk-btn-sm" disabled={action.isPending} onClick={() => setReimportId("")}>Cancel</button>
                <button type="button" className="vk-btn vk-btn-accent vk-btn-sm" disabled={action.isPending} onClick={() => action.mutate(async () => {
                  const result = await practiceApi.allowReimport(item.tombstone_id, "Reimport allowed from the practice workstation", requeue);
                  setReimportId("");
                  if (!result.future_ingestion_unblocked) return "Restoration recorded. Reimport is still blocked.";
                  const status = {
                    not_requested: "", pending: " Watcher requeue is pending.", applied: " The capture was requeued.",
                    source_missing: " The original watched capture is missing.", failed: " Watcher requeue failed.",
                  };
                  return `This capture can now be imported again.${status[result.requeue_status]}`;
                })}>Confirm reimport access</button>
              </div>
            )}
          </li>
        ))}
      </ul>
      <PracticeActionStatus action={action} />
    </section>
  );
}

function ResolveDeletion({ runId, action }: { runId: string; action: ReturnType<typeof usePracticeAction> }) {
  const [decision, setDecision] = useState<"finalize" | "cancel">("cancel");
  const [reason, setReason] = useState("");
  return (
    <details className="vk-inset-flat w-full p-3">
      <summary className="cursor-pointer text-sm font-semibold">Resolve interrupted deletion</summary>
      <form className="mt-3 space-y-2" onSubmit={(event) => {
        event.preventDefault();
        if (!reason.trim()) return;
        action.mutate(async () => {
          const resolved = await practiceApi.resolveDelete(runId, decision, reason.trim());
          if (resolved.cancel_report) return resolved.cancel_report.complete_rollback
            ? "Deletion cancelled." : "Deletion cancelled. Watcher changes need attention.";
          return resolved.delete_outcome?.deleted ? "Deletion finalized." : "Deletion is still pending.";
        });
      }}>
        <label className="vk-label">Recovery action
          <select className="vk-select mt-1" value={decision} disabled={action.isPending} onChange={(event) => setDecision(event.target.value === "finalize" ? "finalize" : "cancel")}>
            <option value="cancel">Cancel deletion and roll back</option><option value="finalize">Finalize deletion of the missing run</option>
          </select>
        </label>
        <label className="vk-label">Resolution reason
          <input className="vk-input mt-1" value={reason} required onChange={(event) => setReason(event.target.value)} disabled={action.isPending} />
        </label>
        <button className="vk-btn vk-btn-secondary" type="submit" disabled={action.isPending || !reason.trim()}>Confirm {decision === "cancel" ? "rollback" : "finalization"}</button>
      </form>
    </details>
  );
}
