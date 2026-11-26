import { ShieldAlert, Trophy, User } from "lucide-react";
import type { ComparabilityGroupDTO, RunSummaryDTO } from "../types/runlens";

interface RunSelectorSidebarProps {
  runs: RunSummaryDTO[];
  groups: ComparabilityGroupDTO[];
  selectedCompKey: string | null;
  onSelectCompKey: (key: string | null) => void;
  selectedRunId: string | null;
  onSelectRun: (runId: string) => void;
  isLoading: boolean;
}

export function RunSelectorSidebar({
  runs,
  groups,
  selectedCompKey,
  onSelectCompKey,
  selectedRunId,
  onSelectRun,
  isLoading,
}: RunSelectorSidebarProps) {
  const filtered = selectedCompKey
    ? runs.filter((r) => r.comparability_key === selectedCompKey)
    : runs;

  return (
    <aside
      aria-label="Local run repository"
      className="flex h-full w-full flex-col border-r border-slate-800 bg-[#0f151e] lg:w-72 lg:shrink-0"
    >
      <div className="border-b border-slate-800 p-3">
        <div className="flex items-center justify-between">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
            Local Runs ({filtered.length})
          </h2>
        </div>
        <label className="sr-only" htmlFor="comp-filter">
          Filter by comparability context
        </label>
        <select
          id="comp-filter"
          value={selectedCompKey ?? ""}
          onChange={(e) => onSelectCompKey(e.target.value || null)}
          className="mt-2 w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-slate-200"
        >
          <option value="">All comparability contexts ({groups.length})</option>
          {groups.map((g) => (
            <option key={g.comparability_key} value={g.comparability_key}>
              {g.map_or_seed} • {g.ruleset} ({g.player_run_count}P / {g.reference_run_count}R)
            </option>
          ))}
        </select>
      </div>

      <div className="flex-1 overflow-y-auto p-2">
        {isLoading ? (
          <div className="space-y-2 p-1" aria-busy="true" aria-label="Loading runs">
            {[0, 1, 2].map((i) => (
              <div key={i} className="h-14 animate-pulse rounded bg-slate-800/70" />
            ))}
          </div>
        ) : filtered.length === 0 ? (
          <div role="status" className="p-4 text-center text-xs text-slate-400">
            No runs in store yet. Ingest telemetry or seed the M1 baseline suite above.
          </div>
        ) : (
          <ul role="list" className="space-y-1.5">
            {filtered.map((run) => {
              const active = run.run_id === selectedRunId;
              return (
                <li key={run.run_id}>
                  <button
                    type="button"
                    aria-current={active ? "true" : undefined}
                    onClick={() => onSelectRun(run.run_id)}
                    className={`w-full rounded border px-2.5 py-2 text-left transition ${
                      active
                        ? "border-sky-500/80 bg-sky-950/40 text-slate-100"
                        : "border-slate-800 bg-slate-900/50 text-slate-300 hover:border-slate-700 hover:bg-slate-900"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-1">
                      <span className="inline-flex items-center gap-1 truncate text-xs font-medium">
                        {run.is_reference ? (
                          <Trophy className="h-3.5 w-3.5 shrink-0 text-amber-400" aria-hidden="true" />
                        ) : (
                          <User className="h-3.5 w-3.5 shrink-0 text-sky-400" aria-hidden="true" />
                        )}
                        <span className="truncate">{run.run_id}</span>
                      </span>
                      <span className="font-mono text-xs font-semibold tabular-nums text-slate-100">
                        {(run.total_time_ms / 1000).toFixed(3)}s
                      </span>
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-slate-400">
                      <span
                        className={`rounded px-1.5 py-0.5 font-medium ${
                          run.is_reference
                            ? "bg-amber-950/70 text-amber-300"
                            : "bg-slate-800 text-slate-300"
                        }`}
                      >
                        {run.is_reference ? "REF" : "PLAYER"}
                      </span>
                      {run.has_attributions && (
                        <span className="rounded bg-emerald-950/80 px-1.5 py-0.5 text-emerald-300">
                          ANALYZED
                        </span>
                      )}
                      {!run.completed && (
                        <span className="rounded bg-rose-950/80 px-1.5 py-0.5 text-rose-300">
                          DNF
                        </span>
                      )}
                      {run.public_policy && !run.public_policy.ml_training_allowed && (
                        <span className="inline-flex items-center gap-0.5 rounded bg-slate-800 px-1.5 py-0.5 text-slate-300">
                          <ShieldAlert className="h-3 w-3 text-amber-400" aria-hidden="true" />
                          NO-ML
                        </span>
                      )}
                    </div>
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </aside>
  );
}
