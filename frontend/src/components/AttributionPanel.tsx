import { AlertTriangle, CheckCircle2, Play, Sparkles } from "lucide-react";
import type {
  CoachingReport,
  NarrationRecord,
  PerformanceAttribution,
  RunSummaryDTO,
} from "../types/vektor";
import { NarratorCard } from "./NarratorCard";

interface AttributionPanelProps {
  run: RunSummaryDTO;
  report: CoachingReport | null;
  attributions: PerformanceAttribution[];
  selectedSegmentId: string | null;
  onSelectSegment: (segId: string) => void;
  onAnalyze: () => void;
  isAnalyzing: boolean;
  analyzeError: string | null;
  latestNarration?: NarrationRecord | null;
  onNarrate?: (force?: boolean) => void;
  isNarrating?: boolean;
  narrateError?: string | null;
}

const SUPPORT_BADGES: Record<
  PerformanceAttribution["support_label"],
  { label: string; style: string }
> = {
  most_supported_explanation: {
    label: "Most supported explanation",
    style: "border-[#A7F3D0] bg-[#ECFDF5] text-[#065F46]",
  },
  plausible_alternative: {
    label: "Plausible alternative",
    style: "border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]",
  },
  low_confidence_signal: {
    label: "Low confidence signal",
    style: "border-[#E6E8EE] bg-[#F4F5F7] text-[#4B5563]",
  },
};

const SHARE_BAR_COLORS = ["#4B5CE7", "#D97706", "#0D9488", "#64748B", "#0284C7"];

export function AttributionPanel({
  run,
  report,
  attributions,
  selectedSegmentId,
  onSelectSegment,
  onAnalyze,
  isAnalyzing,
  analyzeError,
  latestNarration = null,
  onNarrate,
  isNarrating = false,
  narrateError = null,
}: AttributionPanelProps) {
  const totalPositiveMed = attributions.reduce(
    (acc, a) => acc + Math.max(0, a.deficit_ms_median),
    0,
  );

  return (
    <section
      aria-label="Ranked performance attribution hypotheses"
      className="vk-card p-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#E6E8EE] pb-3.5">
        <div>
          <h2 className="text-[15px] font-semibold tracking-[-0.01em] text-[#111827]">
            Ranked Performance Attribution
          </h2>
          {report ? (
            <p className="mt-0.5 text-xs text-[#4B5563]">
              Total gap vs matched reference line:{" "}
              <span
                className={`font-mono font-semibold tabular-nums ${
                  report.total_deficit_ms > 0 ? "text-[#BE123C]" : "text-[#15803D]"
                }`}
              >
                {report.total_deficit_ms >= 0 ? "+" : ""}
                {report.total_deficit_ms.toFixed(0)} ms
              </span>
            </p>
          ) : (
            <p className="mt-0.5 text-xs text-[#5C6470]">
              Run deterministic M1 attribution against comparable reference runs.
            </p>
          )}
        </div>

        {!run.is_reference && (
          <div className="flex flex-wrap items-center gap-2">
            {attributions.length > 0 && onNarrate && (
              <button
                type="button"
                onClick={() => onNarrate(false)}
                disabled={isNarrating}
                className="vk-btn inline-flex min-h-[36px] items-center gap-1.5 whitespace-nowrap rounded-full border border-[#CFD6FC] bg-[#EEF1FF] px-4 py-2 text-xs font-medium text-[#3443C4] hover:bg-[#E0E7FF] disabled:cursor-not-allowed disabled:opacity-55"
              >
                <Sparkles strokeWidth={1.75} className="h-3.5 w-3.5" aria-hidden="true" />
                {isNarrating ? "Queueing…" : "Explain Run"}
              </button>
            )}
            <button
              type="button"
              onClick={onAnalyze}
              disabled={isAnalyzing}
              className="vk-btn inline-flex min-h-[36px] items-center gap-1.5 whitespace-nowrap rounded-full bg-[#4B5CE7] px-4 py-2 text-xs font-medium text-white hover:bg-[#3F4FD6] disabled:cursor-not-allowed disabled:opacity-55"
            >
              <Play strokeWidth={1.75} className="h-3.5 w-3.5" aria-hidden="true" />
              {isAnalyzing
                ? "Analyzing…"
                : attributions.length > 0
                  ? "Re-Analyze Run"
                  : "Analyze Against References"}
            </button>
          </div>
        )}
      </div>

      {narrateError && (
        <div
          role="alert"
          className="mt-3.5 flex items-start gap-2 rounded-lg border border-[#FECDD3] bg-[#FFF1F2] p-3 text-xs text-[#9F1239]"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{narrateError}</span>
        </div>
      )}

      {latestNarration && onNarrate && (
        <NarratorCard
          record={latestNarration}
          onRegenerate={(force) => onNarrate(force)}
          isPending={isNarrating}
        />
      )}

      {analyzeError && (
        <div
          role="alert"
          className="mt-3.5 flex items-start gap-2 rounded-lg border border-[#FECDD3] bg-[#FFF1F2] p-3 text-xs text-[#9F1239]"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{analyzeError}</span>
        </div>
      )}

      {attributions.length === 0 ? (
        <div
          role="status"
          className="mt-4 rounded-[10px] border border-dashed border-[#D5D9E2] bg-[#F8F9FB] px-4 py-7 text-center text-xs text-[#4B5563]"
        >
          {run.is_reference
            ? "Reference benchmark run selected. Pick a player run to inspect ranked gap attributions."
            : "No attributions computed yet. Click Analyze Against References to rank explanations."}
        </div>
      ) : (
        <div className="mt-4">
          {totalPositiveMed > 0 && (
            <div className="mb-3 border-b border-[#E6E8EE] pb-3.5">
              <div className="mb-2 flex items-center justify-between text-[11px] font-medium text-[#4B5563]">
                <span>Deficit share by segment</span>
                <span className="font-mono tabular-nums text-[#111827]">
                  {totalPositiveMed.toFixed(0)} ms attributed
                </span>
              </div>
              <div className="flex h-2 w-full overflow-hidden rounded-full bg-[#ECEEF2]">
                {attributions.map((attr, idx) => {
                  const pct = Math.max(0, attr.deficit_ms_median) / totalPositiveMed;
                  if (pct <= 0) return null;
                  return (
                    <div
                      key={attr.attribution_id}
                      style={{
                        width: `${(pct * 100).toFixed(2)}%`,
                        backgroundColor: SHARE_BAR_COLORS[idx % SHARE_BAR_COLORS.length],
                      }}
                      title={`${attr.segment_id}: ${attr.deficit_ms_median.toFixed(0)} ms (${(
                        pct * 100
                      ).toFixed(0)}%)`}
                    />
                  );
                })}
              </div>
            </div>
          )}

          {/* Flat hairline-divided rows inside card (no nested cards) */}
          <div className="divide-y divide-[#F1F3F6]">
            {attributions.map((attr, idx) => {
              const badge = SUPPORT_BADGES[attr.support_label];
              const isSelected = selectedSegmentId === attr.segment_id;
              const carryMs = attr.evidence_metrics.carryover_ms;
              const intrinsicMs = attr.evidence_metrics.intrinsic_ms;
              const dotColor = SHARE_BAR_COLORS[idx % SHARE_BAR_COLORS.length];

              return (
                <article
                  key={attr.attribution_id}
                  className={`py-4 first:pt-2 last:pb-1 transition-colors ${
                    isSelected ? "-mx-3 rounded-xl bg-[#EEF1FF]/55 px-3" : ""
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className="h-2.5 w-2.5 shrink-0 rounded-full"
                        style={{ backgroundColor: dotColor }}
                        aria-hidden="true"
                      />
                      <button
                        type="button"
                        onClick={() => onSelectSegment(attr.segment_id)}
                        className="font-mono text-xs font-semibold text-[#4B5CE7] hover:underline"
                      >
                        {attr.segment_id}
                      </button>
                      <span
                        className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${badge.style}`}
                      >
                        {attr.rank === 1 ? (
                          <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                        ) : (
                          <Sparkles className="h-3 w-3" aria-hidden="true" />
                        )}
                        {badge.label}
                      </span>
                      <span className="rounded-md bg-[#F4F5F7] px-2 py-0.5 font-mono text-[11px] font-medium text-[#374151]">
                        {attr.primary_factor}
                      </span>
                    </div>

                    <div className="font-mono text-xs font-semibold tabular-nums text-[#111827]">
                      {attr.deficit_ms_low.toFixed(0)}–{attr.deficit_ms_high.toFixed(0)} ms{" "}
                      <span className="font-normal text-[#5C6470]">
                        (med {attr.deficit_ms_median.toFixed(0)} ms)
                      </span>
                    </div>
                  </div>

                  <p className="vk-prose mt-2 max-w-[68ch] text-[13px] leading-relaxed text-[#374151]">
                    {attr.explanation_summary}
                  </p>

                  <div className="mt-2.5 flex flex-wrap gap-x-4 gap-y-1 font-mono text-[11px] text-[#5C6470]">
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
        </div>
      )}
    </section>
  );
}
