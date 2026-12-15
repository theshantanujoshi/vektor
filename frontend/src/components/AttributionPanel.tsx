import { AlertTriangle, CheckCircle2, Play, Sparkles } from "lucide-react";
import type {
  CoachingReport,
  NarrationRecord,
  PerformanceAttribution,
  RunSummaryDTO,
} from "../types/vektor";
import { NarratorCard } from "./NarratorCard";
import { segmentLabel } from "./segmentLabel";
import { readableText } from "./displayLabels";
import "./comparison.css";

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
    style: "vk-chip-success",
  },
  plausible_alternative: {
    label: "Plausible alternative",
    style: "vk-chip-warning",
  },
  low_confidence_signal: {
    label: "Low confidence",
    style: "vk-chip-neutral",
  },
};

const SHARE_BAR_COLORS = ["#4b5ce7", "#b54708", "#0f766e", "#64748b", "#0369a1"];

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
  const visible = selectedSegmentId ? attributions.filter((a) => a.segment_id === selectedSegmentId) : attributions;
  const primary = attributions.filter((a) => a.rank === 1);
  const totalPositiveMed = primary.reduce(
    (acc, a) => acc + Math.max(0, a.deficit_ms_median),
    0,
  );

  return (
    <section aria-label="Ranked performance attribution hypotheses" className="analysis-section">
      <div className="vk-card-header">
        <div className="min-w-0">
          <h2>Where time was lost</h2>
          {report ? (
            <p className="mt-1 flex flex-wrap items-baseline gap-x-2 gap-y-1 text-[11px] text-[var(--text-muted)]">
              <span>Total gap vs matched reference</span>
              <span
                className={`font-mono text-[16px] font-semibold tabular-nums ${
                  report.total_deficit_ms > 0
                    ? "text-[var(--perf-negative)]"
                    : "text-[var(--perf-positive)]"
                }`}
              >
                {report.total_deficit_ms >= 0 ? "+" : ""}
                {report.total_deficit_ms.toFixed(0)} ms
              </span>
            </p>
          ) : (
            <p className="vk-card-subtitle">
              Compare the lap with its references to identify the strongest explanations.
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
                className="vk-btn vk-btn-accent"
              >
                <Sparkles strokeWidth={1.8} className="h-3.5 w-3.5" aria-hidden="true" />
                {isNarrating ? "Queueing…" : "Explain run"}
              </button>
            )}
            <button
              type="button"
              onClick={onAnalyze}
              disabled={isAnalyzing}
              className="vk-btn vk-btn-primary"
            >
              <Play strokeWidth={1.8} className="h-3.5 w-3.5" aria-hidden="true" />
              {isAnalyzing
                ? "Analyzing…"
                : attributions.length > 0
                  ? "Re-analyze run"
                  : "Analyze against references"}
            </button>
          </div>
        )}
      </div>

      {narrateError && (
        <div role="alert" className="vk-alert vk-alert-danger mt-3.5">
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
        <div role="alert" className="vk-alert vk-alert-danger mt-3.5">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{analyzeError}</span>
        </div>
      )}

      {attributions.length === 0 ? (
        <div
          role="status"
          className="mt-4 rounded-[var(--radius-control)] border border-dashed border-[var(--border-strong)] bg-[var(--bg-well)] px-4 py-8 text-center text-[11.5px] leading-relaxed text-[var(--text-secondary)]"
        >
          {run.is_reference
            ? "Reference benchmark selected. Pick a player run to inspect ranked gap attributions."
            : "No attributions computed yet. Analyze against references to rank the causal explanations."}
        </div>
      ) : (
        <div className="mt-4">
          {selectedSegmentId && <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h3 className="font-semibold">{segmentLabel(selectedSegmentId)}</h3>
            <button type="button" className="segment-reset" onClick={() => onSelectSegment(selectedSegmentId)}>Show whole lap</button>
          </div>}
          {selectedSegmentId && visible.length === 0 && <p role="status" className="segment-empty">No loss was attributed to this segment.</p>}
          {!selectedSegmentId && totalPositiveMed > 0 && (
            <div className="mb-3 border-b border-[var(--border-subtle)] pb-3.5">
              <div className="mb-2 flex items-center justify-between text-[10.5px] font-medium text-[var(--text-muted)]">
                <span>Deficit share by segment</span>
                <span className="font-mono tabular-nums text-[var(--text-primary)]">
                  {totalPositiveMed.toFixed(0)} ms attributed
                </span>
              </div>
              <div
                className="flex h-2 w-full overflow-hidden rounded-full bg-[var(--bg-subtle)]"
                role="img"
                aria-label="Share of total time deficit by segment"
              >
                {primary.map((attr, idx) => {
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

          <div className="divide-y divide-[var(--border-subtle)]">
            {visible.map((attr, idx) => {
              const badge = SUPPORT_BADGES[attr.support_label];
              const isSelected = selectedSegmentId === attr.segment_id;
              const carryMs = attr.evidence_metrics.carryover_ms;
              const intrinsicMs = attr.evidence_metrics.intrinsic_ms;
              const dotColor = SHARE_BAR_COLORS[idx % SHARE_BAR_COLORS.length];

              return (
                <article
                  key={attr.attribution_id}
                  className={`relative py-4 first:pt-2 last:pb-1 ${
                    isSelected ? "bg-[var(--accent-tint)]/45" : ""
                  }`}
                >
                  {isSelected && (
                    <span
                      aria-hidden="true"
                      className="absolute left-0 top-2 bottom-2 w-[2px] rounded-full bg-[var(--accent)]"
                    />
                  )}
                  <div className={`flex flex-wrap items-start justify-between gap-2 ${isSelected ? "pl-3" : ""}`}>
                    <div className="flex min-w-0 flex-wrap items-center gap-2">
                      <span
                        className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-[4px] font-mono text-[10px] font-semibold text-white"
                        style={{ backgroundColor: dotColor }}
                        aria-label={`Rank ${attr.rank}`}
                      >
                        {attr.rank}
                      </span>
                      <button
                        type="button"
                        onClick={() => onSelectSegment(attr.segment_id)}
                        aria-pressed={isSelected}
                        title={attr.segment_id}
                        className="font-mono text-[11.5px] font-semibold text-[var(--accent)] hover:underline"
                      >
                        {segmentLabel(attr.segment_id)}
                      </button>
                      <span className={`vk-chip ${badge.style}`}>
                        {attr.rank === 1 ? (
                          <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                        ) : (
                          <Sparkles className="h-3 w-3" aria-hidden="true" />
                        )}
                        {badge.label}
                      </span>
                      <span className="rounded-[4px] bg-[var(--bg-subtle)] px-1.5 py-0.5 font-mono text-[10px] font-medium text-[var(--text-secondary)]">
                        {attr.primary_factor.replaceAll("_", " ")}
                      </span>
                    </div>

                    <div className="shrink-0 text-right">
                      <div className="font-mono text-[13px] font-semibold tabular-nums text-[var(--text-primary)]">
                        {attr.deficit_ms_median.toFixed(0)} ms
                      </div>
                      <div className="font-mono text-[9.5px] tabular-nums text-[var(--text-muted)]">
                        {attr.deficit_ms_low.toFixed(0)}–{attr.deficit_ms_high.toFixed(0)} ms range
                      </div>
                    </div>
                  </div>

                  <p className={`vk-prose mt-2 max-w-[70ch] text-[12.5px] leading-relaxed text-[var(--text-secondary)] ${isSelected ? "pl-3" : ""}`}>
                    {readableText(attr.explanation_summary)}
                  </p>

                  <dl className={`mt-2.5 grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-3 ${isSelected ? "pl-3" : ""}`}>
                    <div>
                      <dt className="vk-stat-label">Confidence</dt>
                      <dd className="mt-0.5 font-mono text-[11px] font-medium tabular-nums text-[var(--text-primary)]">
                        {(attr.provenance.confidence * 100).toFixed(0)}%
                      </dd>
                    </div>
                    <div>
                      <dt className="vk-stat-label">Evidence</dt>
                      <dd className="mt-0.5 font-mono text-[11px] font-medium tabular-nums text-[var(--text-primary)]">
                        {attr.sample_size_refs} refs · {attr.sample_size_player_history} history
                      </dd>
                    </div>
                    <div>
                      <dt className="vk-stat-label">Onset</dt>
                      <dd className="mt-0.5 font-mono text-[11px] font-medium tabular-nums text-[var(--text-primary)]">
                        {attr.onset_s_m.toFixed(1)} m{" "}
                        <span className="font-normal text-[var(--text-muted)]">
                          ({attr.onset_offset_before_segment_m.toFixed(1)} m before segment entry)
                        </span>
                      </dd>
                    </div>
                    {carryMs !== undefined && intrinsicMs !== undefined && (
                      <div className="col-span-2 sm:col-span-3">
                        <dt className="vk-stat-label">Carryover / intrinsic</dt>
                        <dd className="mt-0.5 font-mono text-[11px] font-medium tabular-nums text-[var(--text-primary)]">
                          {carryMs.toFixed(0)} ms / {intrinsicMs.toFixed(0)} ms
                        </dd>
                      </div>
                    )}
                  </dl>
                </article>
              );
            })}
          </div>
        </div>
      )}
    </section>
  );
}
