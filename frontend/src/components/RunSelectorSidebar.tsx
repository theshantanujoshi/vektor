import {
  Activity,
  BarChart3,
  BookOpen,
  Compass,
  Database,
  FlaskConical,
  LayoutDashboard,
  ShieldAlert,
  Trophy,
  User,
  X,
} from "lucide-react";
import type { ComparabilityGroupDTO, RunSummaryDTO } from "../types/vektor";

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
  dataDir?: string;
}

function VektorMark() {
  return (
    <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-[8px] bg-[var(--text-primary)] text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.14)]">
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
  dataDir,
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
          ? "fixed inset-y-0 left-0 z-40 flex w-[280px] shadow-[var(--shadow-popover)]"
          : "hidden lg:sticky lg:top-0 lg:flex lg:h-[100dvh]"
      } shrink-0 flex-col border-r border-[var(--border-subtle)] bg-[var(--bg-surface)] lg:w-[252px]`}
    >
      <div className="flex h-14 items-center justify-between border-b border-[var(--border-subtle)] px-4">
        <div className="flex min-w-0 items-center gap-2.5">
          <VektorMark />
          <div className="min-w-0">
            <div className="truncate text-[13.5px] font-semibold tracking-[-0.015em] text-[var(--text-primary)]">
              Vektor
            </div>
            <div className="truncate text-[10px] font-medium uppercase tracking-[0.07em] text-[var(--text-muted)]">
              Analysis workstation
            </div>
          </div>
        </div>
        {onCloseMobile && (
          <button
            type="button"
            onClick={onCloseMobile}
            aria-label="Close navigation menu"
            className="vk-icon-btn h-8 w-8 border-0 bg-transparent lg:hidden"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        )}
      </div>

      <nav aria-label="Workspace views" className="px-3 pb-2 pt-4">
        <div className="vk-eyebrow px-2 pb-2">Workspace</div>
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
                  className={`vk-btn relative flex h-9 w-full items-center justify-between px-2.5 text-left text-[12.5px] ${
                    active
                      ? "bg-[var(--accent-tint)] font-semibold text-[var(--text-primary)]"
                      : "font-medium text-[var(--text-secondary)] hover:bg-[var(--bg-well)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  {active && (
                    <span
                      aria-hidden="true"
                      className="absolute left-0 top-1/2 h-4 w-[2px] -translate-y-1/2 rounded-full bg-[var(--accent)]"
                    />
                  )}
                  <span className="flex min-w-0 items-center gap-2.5">
                    <Icon
                      strokeWidth={1.7}
                      className={`h-[15px] w-[15px] shrink-0 ${
                        active ? "text-[var(--accent)]" : "text-[var(--text-muted)]"
                      }`}
                      aria-hidden="true"
                    />
                    <span className="truncate">{item.label}</span>
                  </span>
                  {item.badge !== undefined && (
                    <span
                      className={`ml-2 shrink-0 font-mono text-[10.5px] tabular-nums ${
                        active ? "text-[var(--accent-active)]" : "text-[var(--text-muted)]"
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

      <div className="border-t border-[var(--border-subtle)] px-3 pb-2.5 pt-3">
        <div className="flex items-center justify-between px-2">
          <h2 className="vk-eyebrow">
            Runs <span className="ml-1 font-mono text-[10px] text-[var(--text-faint)]">{filtered.length}</span>
          </h2>
          <Activity className="h-3.5 w-3.5 text-[var(--text-faint)]" aria-hidden="true" />
        </div>
        <label
          htmlFor="comp-filter"
          className="mt-2 block px-2 text-[10.5px] font-medium text-[var(--text-muted)]"
        >
          Comparability context
        </label>
        <select
          id="comp-filter"
          value={selectedCompKey ?? ""}
          onChange={(e) => onSelectCompKey(e.target.value || null)}
          className="vk-select mt-1 h-8 min-h-0 px-2 text-[11px]"
        >
          <option value="">All contexts ({groups.length})</option>
          {groups.map((g) => (
            <option key={g.comparability_key} value={g.comparability_key}>
              {g.map_or_seed} • {g.ruleset} ({g.player_run_count}P / {g.reference_run_count}R)
            </option>
          ))}
        </select>
      </div>

      <div className="flex-1 overflow-y-auto px-2 pb-3">
        {isLoading ? (
          <div className="space-y-1.5 py-1" aria-busy="true" aria-label="Loading runs">
            {[0, 1, 2, 3].map((i) => (
              <div key={i} className="vk-skeleton h-12" />
            ))}
          </div>
        ) : filtered.length === 0 ? (
          <div
            role="status"
            className="mx-1 rounded-[var(--radius-control)] border border-dashed border-[var(--border-strong)] bg-[var(--bg-well)] p-4 text-center text-[11px] leading-relaxed text-[var(--text-secondary)]"
          >
            {normalizedQuery
              ? `No runs match "${searchQuery}".`
              : "No runs stored yet. Seed the baseline suite or upload telemetry."}
          </div>
        ) : (
          <ul role="list" className="space-y-0.5">
            {filtered.map((run) => {
              const active = run.run_id === selectedRunId;
              const secs = (run.total_time_ms / 1000).toFixed(3);
              return (
                <li key={run.run_id}>
                  <button
                    type="button"
                    aria-current={active ? "true" : undefined}
                    onClick={() => {
                      onSelectRun(run.run_id);
                      onCloseMobile?.();
                    }}
                    className={`vk-btn relative flex w-full flex-col items-stretch justify-start px-2.5 py-2 text-left ${
                      active
                        ? "bg-[var(--accent-tint)] text-[var(--text-primary)]"
                        : "text-[var(--text-secondary)] hover:bg-[var(--bg-well)]"
                    }`}
                  >
                    {active && (
                      <span
                        aria-hidden="true"
                        className="absolute left-0 top-1/2 h-7 w-[2px] -translate-y-1/2 rounded-full bg-[var(--accent)]"
                      />
                    )}
                    <div className="flex items-center justify-between gap-2">
                      <span className="inline-flex min-w-0 items-center gap-1.5 text-[10.5px] font-medium text-[var(--text-primary)]">
                        {run.is_reference ? (
                          <Trophy
                            strokeWidth={1.8}
                            className="h-3 w-3 shrink-0 text-[var(--warning)]"
                            aria-hidden="true"
                          />
                        ) : (
                          <User
                            strokeWidth={1.8}
                            className={`h-3 w-3 shrink-0 ${
                              active ? "text-[var(--accent)]" : "text-[var(--text-faint)]"
                            }`}
                            aria-hidden="true"
                          />
                        )}
                        <span className="truncate font-mono">{run.run_id}</span>
                      </span>
                      <span className="shrink-0 font-mono text-[11px] font-semibold tabular-nums text-[var(--text-primary)]">
                        {secs}s
                      </span>
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 pl-[18px] text-[9.5px] font-medium uppercase tracking-[0.04em]">
                      <span
                        className={
                          run.is_reference ? "text-[var(--warning)]" : "text-[var(--text-muted)]"
                        }
                      >
                        {run.is_reference ? "Reference" : "Player"}
                      </span>
                      {run.has_attributions && (
                        <span className="inline-flex items-center gap-1 text-[var(--success)]">
                          <span className="h-1 w-1 rounded-full bg-[var(--success)]" aria-hidden="true" />
                          Analyzed
                        </span>
                      )}
                      {!run.completed && <span className="text-[var(--danger)]">DNF</span>}
                      {run.public_policy && !run.public_policy.ml_training_allowed && (
                        <span className="inline-flex items-center gap-0.5 text-[var(--warning)]">
                          <ShieldAlert className="h-2.5 w-2.5" aria-hidden="true" />
                          No-ML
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

      <div className="border-t border-[var(--border-subtle)] px-4 py-2.5">
        {dataDir && (
          <div
            title={dataDir}
            className="flex items-center gap-1.5 text-[10px] text-[var(--text-muted)]"
          >
            <Database className="h-3 w-3 shrink-0 text-[var(--text-faint)]" aria-hidden="true" />
            <span className="truncate font-mono">{dataDir}</span>
          </div>
        )}
        <div className="mt-1 text-[9.5px] font-medium uppercase tracking-[0.06em] text-[var(--text-faint)]">
          M1–M3 · local-first
        </div>
      </div>
    </aside>
  );
}
