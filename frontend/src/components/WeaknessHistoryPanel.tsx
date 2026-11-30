import { Flame, ShieldCheck } from "lucide-react";
import type { PublicSourcePolicy, WeaknessSummaryDTO } from "../types/vektor";

interface WeaknessHistoryPanelProps {
  weaknesses: WeaknessSummaryDTO | undefined;
  publicSources: PublicSourcePolicy[];
}

export function WeaknessHistoryPanel({ weaknesses, publicSources }: WeaknessHistoryPanelProps) {
  const maxDeficit =
    weaknesses && weaknesses.items.length > 0
      ? Math.max(1, ...weaknesses.items.map((i) => i.total_median_deficit_ms))
      : 1;

  return (
    <section
      aria-label="Player weakness history and public benchmark policies"
      className="grid grid-cols-1 gap-4 lg:grid-cols-2"
    >
      <div className="vk-card p-5">
        <div className="vk-card-header">
          <div>
            <span className="vk-eyebrow">History</span>
            <h2 className="vk-card-title mt-1">Recurring rank-1 weaknesses</h2>
            <p className="vk-card-subtitle">
              Repeated deficit drivers aggregated across runs in this comparability context.
            </p>
          </div>
          <span className="vk-chip vk-chip-neutral font-mono font-medium">
            {weaknesses?.items.length ?? 0} tracked
          </span>
        </div>

        {!weaknesses || weaknesses.items.length === 0 ? (
          <p
            role="status"
            className="mt-4 rounded-[var(--radius-control)] border border-dashed border-[var(--border-strong)] bg-[var(--bg-well)] px-4 py-8 text-center text-[11.5px] text-[var(--text-secondary)]"
          >
            No recurring weaknesses aggregated for this comparability key yet.
          </p>
        ) : (
          <ul role="list" className="mt-2 divide-y divide-[var(--border-subtle)]">
            {weaknesses.items.map((item) => {
              const widthPct = Math.min(
                100,
                Math.max(8, (item.total_median_deficit_ms / maxDeficit) * 100),
              );
              return (
                <li key={item.key} className="py-3 first:pt-2.5 last:pb-0">
                  <div className="flex items-center justify-between gap-3">
                    <div className="flex min-w-0 items-center gap-2.5">
                      <span className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-[5px] border border-[var(--border-subtle)] bg-[var(--bg-well)] text-[var(--warning)]">
                        <Flame strokeWidth={1.7} className="h-3.5 w-3.5" aria-hidden="true" />
                      </span>
                      <div className="min-w-0">
                        <div className="truncate font-mono text-[11.5px] font-semibold text-[var(--text-primary)]">
                          {item.segment_id}
                        </div>
                        <div className="truncate font-mono text-[10px] text-[var(--text-muted)]">
                          {item.primary_factor}
                        </div>
                      </div>
                    </div>
                    <div className="shrink-0 text-right font-mono text-[11px] tabular-nums">
                      <span className="font-semibold text-[var(--text-primary)]">
                        {item.total_median_deficit_ms.toFixed(0)} ms
                      </span>
                      <span className="ml-2 rounded-[4px] bg-[var(--bg-subtle)] px-1.5 py-0.5 text-[9.5px] font-medium text-[var(--text-secondary)]">
                        {item.count}×
                      </span>
                    </div>
                  </div>
                  <div className="mt-2 h-1 w-full overflow-hidden rounded-full bg-[var(--bg-subtle)]">
                    <div
                      className="h-full rounded-full bg-[var(--accent)]"
                      style={{ width: `${widthPct.toFixed(1)}%` }}
                    />
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <div className="vk-card p-5">
        <div className="vk-card-header">
          <div>
            <span className="vk-eyebrow">Licensing</span>
            <h2 className="vk-card-title mt-1">Public source ledger</h2>
            <p className="vk-card-subtitle">
              Provenance and ML-training permissions recorded for imported benchmarks.
            </p>
          </div>
          <span className="vk-chip vk-chip-neutral font-mono font-medium">
            {publicSources.length} policies
          </span>
        </div>

        {publicSources.length === 0 ? (
          <p
            role="status"
            className="mt-4 rounded-[var(--radius-control)] border border-dashed border-[var(--border-strong)] bg-[var(--bg-well)] px-4 py-8 text-center text-[11.5px] text-[var(--text-secondary)]"
          >
            No external public benchmark policies recorded in the local store.
          </p>
        ) : (
          <ul role="list" className="mt-2 divide-y divide-[var(--border-subtle)]">
            {publicSources.map((pol) => (
              <li key={pol.origin_url} className="py-3 first:pt-2.5 last:pb-0">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="min-w-0 truncate font-mono text-[11px] font-medium text-[var(--text-primary)]">
                    {pol.origin_url}
                  </span>
                  <span
                    className={`vk-chip shrink-0 font-mono ${
                      pol.ml_training_allowed ? "vk-chip-success" : "vk-chip-warning"
                    }`}
                  >
                    <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                    ml_training_allowed={String(pol.ml_training_allowed)}
                  </span>
                </div>
                <div className="mt-1 text-[10.5px] leading-relaxed text-[var(--text-muted)]">
                  {pol.license_name} · uses: {pol.allowed_uses.join(", ")}
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}
