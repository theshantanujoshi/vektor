import { ShieldCheck } from "lucide-react";
import type { PublicSourcePolicy, WeaknessSummaryDTO } from "../types/runlens";

interface WeaknessHistoryPanelProps {
  weaknesses: WeaknessSummaryDTO | undefined;
  publicSources: PublicSourcePolicy[];
}

export function WeaknessHistoryPanel({ weaknesses, publicSources }: WeaknessHistoryPanelProps) {
  return (
    <section
      aria-label="Player weakness history and public benchmark policies"
      className="grid grid-cols-1 gap-3 lg:grid-cols-2"
    >
      <div className="rounded border border-slate-800 bg-[#111822] p-3">
        <h3 className="text-sm font-semibold text-slate-100">Recurring Rank-1 Weaknesses</h3>
        {!weaknesses || weaknesses.items.length === 0 ? (
          <p className="mt-2 text-xs text-slate-400">
            No recurring weaknesses aggregated for this comparability key yet.
          </p>
        ) : (
          <ul className="mt-2 space-y-1.5 font-mono text-xs">
            {weaknesses.items.map((item) => (
              <li
                key={item.key}
                className="flex items-center justify-between rounded border border-slate-800 bg-[#0d131b] px-2.5 py-1.5"
              >
                <span>
                  <span className="text-sky-300">{item.segment_id}</span> •{" "}
                  <span className="text-slate-300">{item.primary_factor}</span>
                </span>
                <span className="tabular-nums text-slate-200">
                  {item.count}x • {item.total_median_deficit_ms.toFixed(0)} ms
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="rounded border border-slate-800 bg-[#111822] p-3">
        <h3 className="text-sm font-semibold text-slate-100">Public Source Licensing Ledger</h3>
        {publicSources.length === 0 ? (
          <p className="mt-2 text-xs text-slate-400">
            No external public benchmark policies recorded in local store.
          </p>
        ) : (
          <ul className="mt-2 space-y-1.5 text-xs">
            {publicSources.map((pol) => (
              <li
                key={pol.origin_url}
                className="rounded border border-slate-800 bg-[#0d131b] px-2.5 py-1.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate font-mono text-slate-200">{pol.origin_url}</span>
                  <span className="inline-flex shrink-0 items-center gap-1 rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[11px] text-amber-300">
                    <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                    ml_training_allowed={String(pol.ml_training_allowed)}
                  </span>
                </div>
                <div className="mt-0.5 text-[11px] text-slate-400">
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
