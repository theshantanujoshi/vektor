import { Flame, ShieldCheck } from "lucide-react";
import type { PublicSourcePolicy, WeaknessSummaryDTO } from "../types/runlens";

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
      <div className="rl-card p-5">
        <div className="flex items-center justify-between border-b border-[#E6E8EE] pb-3">
          <h2 className="text-[15px] font-semibold tracking-[-0.01em] text-[#111827]">
            Recurring Rank-1 Weaknesses
          </h2>
          <span className="font-mono text-xs tabular-nums text-[#5C6470]">
            {weaknesses?.items.length ?? 0} tracked
          </span>
        </div>

        {!weaknesses || weaknesses.items.length === 0 ? (
          <p className="mt-4 rounded-[10px] border border-dashed border-[#D5D9E2] bg-[#F8F9FB] px-4 py-6 text-center text-xs text-[#4B5563]">
            No recurring weaknesses aggregated for this comparability key yet.
          </p>
        ) : (
          <ul role="list" className="mt-3 divide-y divide-[#F1F3F6]">
            {weaknesses.items.map((item) => {
              const widthPct = Math.min(
                100,
                Math.max(8, (item.total_median_deficit_ms / maxDeficit) * 100),
              );
              return (
                <li key={item.key} className="py-2.5 first:pt-1 last:pb-0">
                  <div className="flex items-center justify-between gap-3">
                    <div className="flex min-w-0 items-center gap-2.5">
                      <span className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-[#E6E8EE] bg-[#F8F9FB] text-[#4B5CE7]">
                        <Flame strokeWidth={1.65} className="h-3.5 w-3.5" aria-hidden="true" />
                      </span>
                      <div className="min-w-0">
                        <div className="truncate font-mono text-xs font-semibold text-[#111827]">
                          {item.segment_id}
                        </div>
                        <div className="truncate font-mono text-[11px] text-[#5C6470]">
                          {item.primary_factor}
                        </div>
                      </div>
                    </div>
                    <div className="shrink-0 text-right font-mono text-xs tabular-nums">
                      <span className="font-semibold text-[#111827]">
                        {item.total_median_deficit_ms.toFixed(0)} ms
                      </span>
                      <span className="ml-2 rounded-full bg-[#F4F5F7] px-1.5 py-0.5 text-[10px] font-medium text-[#4B5563]">
                        {item.count}×
                      </span>
                    </div>
                  </div>
                  <div className="mt-2 h-1 w-full overflow-hidden rounded-full bg-[#F1F3F6]">
                    <div
                      className="h-full rounded-full bg-[#4B5CE7]"
                      style={{ width: `${widthPct.toFixed(1)}%` }}
                    />
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <div className="rl-card p-5">
        <div className="flex items-center justify-between border-b border-[#E6E8EE] pb-3">
          <h2 className="text-[15px] font-semibold tracking-[-0.01em] text-[#111827]">
            Public Source Licensing Ledger
          </h2>
          <span className="font-mono text-xs tabular-nums text-[#5C6470]">
            {publicSources.length} policies
          </span>
        </div>

        {publicSources.length === 0 ? (
          <p className="mt-4 rounded-[10px] border border-dashed border-[#D5D9E2] bg-[#F8F9FB] px-4 py-6 text-center text-xs text-[#4B5563]">
            No external public benchmark policies recorded in local store.
          </p>
        ) : (
          <ul role="list" className="mt-3 divide-y divide-[#F1F3F6]">
            {publicSources.map((pol) => (
              <li key={pol.origin_url} className="py-2.5 text-xs first:pt-1 last:pb-0">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="truncate font-mono font-medium text-[#111827]">
                    {pol.origin_url}
                  </span>
                  <span
                    className={`inline-flex shrink-0 items-center gap-1 rounded-full border px-2 py-0.5 font-mono text-[10px] font-semibold ${
                      pol.ml_training_allowed
                        ? "border-[#A7F3D0] bg-[#ECFDF5] text-[#065F46]"
                        : "border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]"
                    }`}
                  >
                    <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                    ml_training_allowed={String(pol.ml_training_allowed)}
                  </span>
                </div>
                <div className="mt-1 text-[11px] text-[#4B5563]">
                  {pol.license_name} • uses: {pol.allowed_uses.join(", ")}
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}
