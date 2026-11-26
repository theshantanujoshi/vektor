import { AlertTriangle, CheckCircle2, Play, Sparkles } from "lucide-react";
import type { CoachingReport, PerformanceAttribution, RunSummaryDTO } from "../types/runlens";

interface AttributionPanelProps {
  run: RunSummaryDTO;
  report: CoachingReport | null;
  attributions: PerformanceAttribution[];
  selectedSegmentId: string | null;
  onSelectSegment: (segId: string) => void;
  onAnalyze: () => void;
  isAnalyzing: boolean;
  analyzeError: string | null;
}

const SUPPORT_BADGES: Record<
  PerformanceAttribution["support_label"],
  { label: string; style: string }
> = {
  most_supported_explanation: {
    label: "Most supported explanation",
    style: "border-emerald-700/70 bg-emerald-950/60 text-emerald-200",
  },
  plausible_alternative: {
    label: "Plausible alternative",
    style: "border-amber-700/70 bg-amber-950/50 text-amber-200",
  },
  low_confidence_signal: {
    label: "Low confidence signal",
    style: "border-slate-600 bg-slate-800 text-slate-300",
  },
};

export function AttributionPanel({
  run,
  report,
  attributions,
  selectedSegmentId,
  onSelectSegment,
  onAnalyze,
  isAnalyzing,
  analyzeError,
}: AttributionPanelProps) {
  return (
    <section
      aria-label="Ranked performance attribution hypotheses"
      className="rounded border border-slate-800 bg-[#111822] p-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2.5">
        <div>
          <h3 className="text-sm font-semibold text-slate-100">
            Ranked Performance Attribution
          </h3>
          {report ? (
            <p className="font-mono text-xs tabular-nums text-slate-300">
              Total gap vs matched reference line:{" "}
              <span className="font-semibold text-rose-300">
                {report.total_deficit_ms >= 0 ? "+" : ""}
                {report.total_deficit_ms.toFixed(0)} ms
              </span>
            </p>
          ) : (
            <p className="text-xs text-slate-400">
              Run M1 attribution against comparable reference runs.
            </p>
          )}
        </div>

        {!run.is_reference && (
          <button
            type="button"
            onClick={onAnalyze}
            disabled={isAnalyzing}
            className="inline-flex items-center gap-1.5 rounded bg-sky-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-sky-500 disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5" aria-hidden="true" />
            {isAnalyzing
              ? "Analyzing..."
              : attributions.length > 0
                ? "Re-Analyze Run"
                : "Analyze Against References"}
          </button>
        )}
      </div>

      {analyzeError && (
        <div
          role="alert"
          className="mt-2.5 flex items-start gap-2 rounded border border-rose-700/70 bg-rose-950/50 p-2.5 text-xs text-rose-200"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{analyzeError}</span>
        </div>
      )}

      {attributions.length === 0 ? (
        <div role="status" className="py-6 text-center text-xs text-slate-400">
          {run.is_reference
            ? "Reference benchmark run selected. Pick a player run to compute attributed deficits."
            : "No attributions persisted yet. Click 'Analyze Against References' to rank gap explanations."}
        </div>
      ) : (
        <div className="mt-3 space-y-2.5">
          {attributions.map((attr) => {
            const badge = SUPPORT_BADGES[attr.support_label];
            const isSelected = selectedSegmentId === attr.segment_id;
            const carryMs = attr.evidence_metrics.carryover_ms;
            const intrinsicMs = attr.evidence_metrics.intrinsic_ms;
            return (
              <article
                key={attr.attribution_id}
                className={`rounded border p-2.5 transition ${
                  isSelected
                    ? "border-sky-500 bg-sky-950/25"
                    : "border-slate-800 bg-[#0d131b]"
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() => onSelectSegment(attr.segment_id)}
                      className="font-mono text-xs font-semibold text-sky-300 hover:underline"
                    >
                      {attr.segment_id}
                    </button>
                    <span
                      className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] font-medium ${badge.style}`}
                    >
                      {attr.rank === 1 ? (
                        <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                      ) : (
                        <Sparkles className="h-3 w-3" aria-hidden="true" />
                      )}
                      {badge.label}
                    </span>
                    <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[11px] text-slate-200">
                      {attr.primary_factor}
                    </span>
                  </div>
                  <div className="font-mono text-xs tabular-nums text-slate-200">
                    {attr.deficit_ms_low.toFixed(0)}–{attr.deficit_ms_high.toFixed(0)} ms (med{" "}
                    {attr.deficit_ms_median.toFixed(0)} ms)
                  </div>
                </div>

                <p className="mt-1.5 text-xs leading-relaxed text-slate-300">
                  {attr.explanation_summary}
                </p>

                <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 font-mono text-[11px] text-slate-400">
                  <span>conf: {(attr.provenance.confidence * 100).toFixed(0)}%</span>
                  <span>refs: {attr.sample_size_refs}</span>
                  <span>history: {attr.sample_size_player_history}</span>
                  <span>
                    onset: s={attr.onset_s_m.toFixed(1)}m (
                    {attr.onset_offset_before_segment_m.toFixed(1)}m pre-entry)
                  </span>
                  {carryMs !== undefined && intrinsicMs !== undefined && (
                    <span>
                      carryover {carryMs.toFixed(0)}ms / intrinsic {intrinsicMs.toFixed(0)}ms
                    </span>
                  )}
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
