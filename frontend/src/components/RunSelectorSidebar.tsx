import {
  Activity,
  BarChart3,
  BookOpen,
  Compass,
  FlaskConical,
  LayoutDashboard,
  ShieldAlert,
  Trophy,
  User,
  X,
} from "lucide-react";
import type { ComparabilityGroupDTO, RunSummaryDTO } from "../types/runlens";

export type DashboardSection =
  | "overview"
  | "telemetry"
  | "attributions"
  | "hypotheses"
  | "history";

interface RunSelectorSidebarProps {
  runs: RunSummaryDTO[];
  groups: ComparabilityGroupDTO[];
  selectedCompKey: string | null;
  onSelectCompKey: (key: string | null) => void;
  selectedRunId: string | null;
  onSelectRun: (runId: string) => void;
  activeSection: DashboardSection;
  onSelectSection: (section: DashboardSection) => void;
  attributionCount: number;
  hypothesisCount: number;
  searchQuery: string;
  isLoading: boolean;
  mobileOpen?: boolean;
  onCloseMobile?: () => void;
}

function RunLensMark() {
  return (
    <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-[#111827] text-white">
      <svg
        viewBox="0 0 24 24"
        className="h-4 w-4"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <path d="M4 17c3-9 8-11 16-9" />
        <path d="M5 17c4-5 8-6 15-4" stroke="#8C9BFF" />
        <circle cx="12" cy="9" r="2" fill="currentColor" stroke="none" />
      </svg>
    </span>
  );
}

export function RunSelectorSidebar({
  runs,
  groups,
  selectedCompKey,
  onSelectCompKey,
  selectedRunId,
  onSelectRun,
  activeSection,
  onSelectSection,
  attributionCount,
  hypothesisCount,
  searchQuery,
  isLoading,
  mobileOpen = false,
  onCloseMobile,
}: RunSelectorSidebarProps) {
  const normalizedQuery = searchQuery.trim().toLowerCase();
  const filtered = runs.filter((r) => {
    if (selectedCompKey && r.comparability_key !== selectedCompKey) return false;
    if (!normalizedQuery) return true;
    return (
      r.run_id.toLowerCase().includes(normalizedQuery) ||
      r.player_id.toLowerCase().includes(normalizedQuery) ||
      (r.map_name ?? r.map_or_seed).toLowerCase().includes(normalizedQuery)
    );
  });

  const navItems: {
    id: DashboardSection;
    label: string;
    icon: typeof LayoutDashboard;
    badge?: number;
  }[] = [
    { id: "overview", label: "Overview", icon: LayoutDashboard },
    { id: "telemetry", label: "Corridor & Telemetry", icon: Compass },
    {
      id: "attributions",
      label: "Attributions",
      icon: BarChart3,
      badge: attributionCount > 0 ? attributionCount : undefined,
    },
    {
      id: "hypotheses",
      label: "Hypotheses",
      icon: FlaskConical,
      badge: hypothesisCount > 0 ? hypothesisCount : undefined,
    },
    { id: "history", label: "History & Licensing", icon: BookOpen },
  ];

  const handleNavClick = (section: DashboardSection) => {
    onSelectSection(section);
    onCloseMobile?.();
  };

  return (
    <aside
      aria-label="Local run repository and workspace navigation"
      className={`${
        mobileOpen
          ? "fixed inset-y-0 left-0 z-40 flex shadow-xl"
          : "hidden lg:sticky lg:top-0 lg:flex lg:h-[100dvh]"
      } w-72 shrink-0 flex-col border-r border-[#E6E8EE] bg-white`}
    >
      <div className="flex h-16 items-center justify-between border-b border-[#E6E8EE] px-4">
        <div className="flex min-w-0 items-center gap-2.5">
          <RunLensMark />
          <div className="min-w-0">
            <div className="truncate text-sm font-semibold tracking-tight text-[#111827]">
              RunLens
            </div>
            <div className="truncate text-[11px] font-medium text-[#5C6470]">
              M1 Frozen Engine
            </div>
          </div>
        </div>
        {onCloseMobile && (
          <button
            type="button"
            onClick={onCloseMobile}
            aria-label="Close navigation menu"
            className="rl-btn flex h-9 w-9 items-center justify-center rounded-lg text-[#4B5563] hover:bg-[#F4F5F7] lg:hidden"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        )}
      </div>

      <nav aria-label="Workspace views" className="px-3 pt-3 pb-2">
        <ul role="list" className="space-y-0.5">
          {navItems.map((item) => {
            const Icon = item.icon;
            const active = activeSection === item.id;
            return (
              <li key={item.id}>
                <button
                  type="button"
                  onClick={() => handleNavClick(item.id)}
                  aria-current={active ? "page" : undefined}
                  className={`rl-btn flex min-h-[36px] w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left text-[13px] font-medium ${
                    active
                      ? "bg-[#F2F4F7] text-[#111827]"
                      : "text-[#4B5563] hover:bg-[#F7F8FA] hover:text-[#111827]"
                  }`}
                >
                  <span className="flex items-center gap-2.5">
                    <Icon
                      strokeWidth={1.65}
                      className={`h-4 w-4 shrink-0 ${
                        active ? "text-[#4B5CE7]" : "text-[#5C6470]"
                      }`}
                      aria-hidden="true"
                    />
                    <span>{item.label}</span>
                  </span>
                  {item.badge !== undefined && (
                    <span
                      className={`rounded-md px-1.5 py-0.5 font-mono text-[11px] tabular-nums ${
                        active
                          ? "bg-white text-[#111827] ring-1 ring-[#E6E8EE]"
                          : "bg-[#F4F5F7] text-[#4B5563]"
                      }`}
                    >
                      {item.badge}
                    </span>
                  )}
                </button>
              </li>
            );
          })}
        </ul>
      </nav>

      <div className="border-t border-[#E6E8EE] px-3 pt-4 pb-2.5">
        <div className="flex items-center justify-between px-1">
          <h2 className="text-[11px] font-semibold uppercase tracking-[0.06em] text-[#5C6470]">
            Local Runs ({filtered.length})
          </h2>
          <Activity className="h-3.5 w-3.5 text-[#5C6470]" aria-hidden="true" />
        </div>
        <label
          htmlFor="comp-filter"
          className="mt-2.5 block px-1 text-[11px] font-medium text-[#4B5563]"
        >
          Comparability context
        </label>
        <select
          id="comp-filter"
          value={selectedCompKey ?? ""}
          onChange={(e) => onSelectCompKey(e.target.value || null)}
          className="mt-1 min-h-[34px] w-full rounded-lg border border-[#D5D9E2] bg-[#F8F9FB] px-2.5 py-1.5 text-base font-medium text-[#111827] hover:border-[#BFC6D4] sm:text-xs"
        >
          <option value="">All contexts ({groups.length})</option>
          {groups.map((g) => (
            <option key={g.comparability_key} value={g.comparability_key}>
              {g.map_or_seed} • {g.ruleset} ({g.player_run_count}P / {g.reference_run_count}R)
            </option>
          ))}
        </select>
      </div>

      <div className="flex-1 overflow-y-auto px-3 pb-4">
        {isLoading ? (
          <div className="space-y-2 py-1" aria-busy="true" aria-label="Loading runs">
            {[0, 1, 2, 3].map((i) => (
              <div
                key={i}
                className="h-14 animate-pulse rounded-[10px] border border-[#E6E8EE] bg-[#F4F5F7]"
              />
            ))}
          </div>
        ) : filtered.length === 0 ? (
          <div
            role="status"
            className="rounded-[10px] border border-dashed border-[#D5D9E2] bg-[#F8F9FB] p-4 text-center text-xs text-[#4B5563]"
          >
            {normalizedQuery
              ? `No runs match "${searchQuery}".`
              : "No runs stored yet. Seed the M1 baseline suite or upload telemetry."}
          </div>
        ) : (
          <ul role="list" className="divide-y divide-[#F1F3F6]">
            {filtered.map((run) => {
              const active = run.run_id === selectedRunId;
              const secs = (run.total_time_ms / 1000).toFixed(3);
              return (
                <li key={run.run_id} className="py-1 first:pt-0">
                  <button
                    type="button"
                    aria-current={active ? "true" : undefined}
                    onClick={() => {
                      onSelectRun(run.run_id);
                      onCloseMobile?.();
                    }}
                    className={`rl-btn w-full rounded-[10px] px-2.5 py-2 text-left ${
                      active
                        ? "bg-[#EEF1FF] text-[#111827] ring-1 ring-[#4B5CE7]"
                        : "bg-white text-[#4B5563] hover:bg-[#F7F8FA]"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="inline-flex min-w-0 items-center gap-1.5 text-xs font-semibold text-[#111827]">
                        {run.is_reference ? (
                          <Trophy
                            strokeWidth={1.75}
                            className="h-3.5 w-3.5 shrink-0 text-[#B45309]"
                            aria-hidden="true"
                          />
                        ) : (
                          <User
                            strokeWidth={1.75}
                            className={`h-3.5 w-3.5 shrink-0 ${
                              active ? "text-[#4B5CE7]" : "text-[#5C6470]"
                            }`}
                            aria-hidden="true"
                          />
                        )}
                        <span className="truncate font-mono">{run.run_id}</span>
                      </span>
                      <span className="shrink-0 font-mono text-xs font-semibold tabular-nums text-[#111827]">
                        {secs}s
                      </span>
                    </div>
                    <div className="mt-1.5 flex flex-wrap items-center gap-1 text-[10px] font-semibold uppercase tracking-[0.04em]">
                      <span
                        className={`rounded-full px-1.5 py-0.5 ${
                          run.is_reference
                            ? "bg-[#FFFBEB] text-[#92400E]"
                            : "bg-[#F4F5F7] text-[#4B5563]"
                        }`}
                      >
                        {run.is_reference ? "REF" : "PLAYER"}
                      </span>
                      {run.has_attributions && (
                        <span className="rounded-full bg-[#ECFDF5] px-1.5 py-0.5 text-[#065F46]">
                          ANALYZED
                        </span>
                      )}
                      {!run.completed && (
                        <span className="rounded-full bg-[#FFF1F2] px-1.5 py-0.5 text-[#9F1239]">
                          DNF
                        </span>
                      )}
                      {run.public_policy && !run.public_policy.ml_training_allowed && (
                        <span className="inline-flex items-center gap-0.5 rounded-full bg-[#FFFBEB] px-1.5 py-0.5 text-[#92400E]">
                          <ShieldAlert className="h-2.5 w-2.5" aria-hidden="true" />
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
