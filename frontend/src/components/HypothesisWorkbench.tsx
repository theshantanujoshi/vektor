import { useEffect, useState } from "react";
import {
  CheckCircle2,
  FlaskConical,
  HelpCircle,
  PlayCircle,
  Sparkles,
  XCircle,
} from "lucide-react";
import { ApiClientError } from "../api/client";
import { useSeedSyntheticMutation, useVerifyMutation } from "../api/queries";
import type { CoachingHypothesis, NarrationRecord, RunSummaryDTO } from "../types/vektor";
import { NarratorCard } from "./NarratorCard";
import { segmentLabel } from "./segmentLabel";
import "./comparison.css";

interface HypothesisWorkbenchProps {
  hypotheses: CoachingHypothesis[];
  comparablePlayerRuns: RunSummaryDTO[];
  selectedSegmentId: string | null;
  onClearSegment?: () => void;
  narrationsByHypothesis?: Record<string, NarrationRecord[]>;
  onNarrateHypothesis?: (hypothesisId: string, force?: boolean) => void;
  narratingHypothesisId?: string | null;
}

const VERDICT_META: Record<
  CoachingHypothesis["status"],
  { label: string; style: string; icon: typeof CheckCircle2 }
> = {
  proposed: {
    label: "Proposed",
    style: "vk-chip-neutral",
    icon: HelpCircle,
  },
  testing: {
    label: "Testing",
    style: "vk-chip-accent",
    icon: FlaskConical,
  },
  supported: {
    label: "SUPPORTED",
    style: "vk-chip-success",
    icon: CheckCircle2,
  },
  refuted: {
    label: "Refuted",
    style: "vk-chip-danger",
    icon: XCircle,
  },
  not_executed: {
    label: "Not executed",
    style: "vk-chip-warning",
    icon: HelpCircle,
  },
  inconclusive: {
    label: "Inconclusive",
    style: "vk-chip-neutral",
    icon: HelpCircle,
  },
};

export function HypothesisWorkbench({
  hypotheses,
  comparablePlayerRuns,
  selectedSegmentId,
  onClearSegment,
  narrationsByHypothesis = {},
  onNarrateHypothesis,
  narratingHypothesisId = null,
}: HypothesisWorkbenchProps) {
  const [selectedFollowups, setSelectedFollowups] = useState<string[]>([]);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const seedMut = useSeedSyntheticMutation();
  const verifyMut = useVerifyMutation();

  const visibleHyps = selectedSegmentId
    ? hypotheses.filter((h) => h.segment_id === selectedSegmentId)
    : hypotheses;

  useEffect(() => {
    const validIds = new Set(comparablePlayerRuns.map((r) => r.run_id));
    setSelectedFollowups((prev) => prev.filter((id) => validIds.has(id)));
  }, [comparablePlayerRuns]);

  const toggleRunId = (runId: string) => {
    setSelectedFollowups((prev) =>
      prev.includes(runId) ? prev.filter((x) => x !== runId) : [...prev, runId],
    );
  };

  const handleGenerateFollowup = async (
    scenario: "followup_complied" | "followup_not_executed" | "followup_refuted_line",
  ) => {
    setErrorMsg(null);
    try {
      const res = await seedMut.mutateAsync({ scenario });
      setSelectedFollowups(res.created_runs.map((r) => r.run_id));
    } catch (err) {
      setErrorMsg(err instanceof ApiClientError ? `${err.code}: ${err.message}` : String(err));
    }
  };

  const handleVerify = async (hypothesisId: string) => {
    if (selectedFollowups.length === 0) return;
    setErrorMsg(null);
    try {
      await verifyMut.mutateAsync({ hypothesisId, followupRunIds: selectedFollowups });
    } catch (err) {
      setErrorMsg(err instanceof ApiClientError ? `${err.code}: ${err.message}` : String(err));
    }
  };

  return (
    <section aria-label="Falsifiable coaching hypothesis workbench" className="analysis-section">
      <div className="vk-card-header">
        <div className="min-w-0">
          <h2>Next attempt</h2>
          <p className="vk-card-subtitle">
            Test a coaching hypothesis against comparable follow-up laps.
          </p>
        </div>

        <details className="sample-followups">
          <summary>Sample follow-up laps</summary>
          <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={() => handleGenerateFollowup("followup_complied")}
            disabled={seedMut.isPending}
            aria-label="Practice: Complied"
            className="vk-btn vk-btn-secondary vk-btn-sm"
          >
            <span className="h-1.5 w-1.5 rounded-full bg-[var(--success)]" aria-hidden="true" />
            Complied
          </button>
          <button
            type="button"
            onClick={() => handleGenerateFollowup("followup_not_executed")}
            disabled={seedMut.isPending}
            aria-label="Practice: Not Executed"
            className="vk-btn vk-btn-secondary vk-btn-sm"
          >
            <span className="h-1.5 w-1.5 rounded-full bg-[var(--warning)]" aria-hidden="true" />
            Not executed
          </button>
          <button
            type="button"
            onClick={() => handleGenerateFollowup("followup_refuted_line")}
            disabled={seedMut.isPending}
            aria-label="Practice: Refuted Line"
            className="vk-btn vk-btn-secondary vk-btn-sm"
          >
            <span className="h-1.5 w-1.5 rounded-full bg-[var(--danger)]" aria-hidden="true" />
            Refuted line
          </button>
          </div>
        </details>
      </div>

      {errorMsg && (
        <div role="alert" className="vk-alert vk-alert-danger mt-3.5">
          {errorMsg}
        </div>
      )}

      {selectedSegmentId && <div className="mt-3 flex items-baseline justify-between gap-2">
        <h3 className="font-semibold">{segmentLabel(selectedSegmentId)}</h3>
        {onClearSegment && <button type="button" className="segment-reset" onClick={onClearSegment}>Show whole lap</button>}
      </div>}
      {visibleHyps.length === 0 ? (
        <div
          role="status"
          className="mt-4 rounded-[var(--radius-control)] border border-dashed border-[var(--border-strong)] bg-[var(--bg-well)] px-4 py-8 text-center text-[11.5px] text-[var(--text-secondary)]"
        >
          {selectedSegmentId ? "No coaching hypotheses for this segment." : "No coaching hypotheses generated for this run yet."}
        </div>
      ) : (
        <div className="mt-4">
          <div className="vk-inset-flat px-3 py-3">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-[10.5px] font-medium text-[var(--text-muted)]">
              <span>
                Subsequent runs to test{" "}
                <span className="font-mono text-[var(--text-primary)]">
                  ({selectedFollowups.length} selected)
                </span>
              </span>
              {selectedFollowups.length > 0 && (
                <button
                  type="button"
                  onClick={() => setSelectedFollowups([])}
                  className="text-[10.5px] font-medium text-[var(--accent)] hover:underline"
                >
                  Clear selection
                </button>
              )}
            </div>
            {comparablePlayerRuns.length === 0 ? (
              <p className="text-[11px] leading-relaxed text-[var(--text-muted)]">
                Import a follow-up lap on the same track and ruleset, or try a sample follow-up.
              </p>
            ) : (
              <div className="flex flex-wrap gap-1.5">
                {comparablePlayerRuns.map((r) => {
                  const checked = selectedFollowups.includes(r.run_id);
                  return (
                    <label
                      key={r.run_id}
                      className={`inline-flex min-h-[30px] max-w-full cursor-pointer items-center gap-2 rounded-[var(--radius-control)] border px-2.5 py-1 font-mono text-[10.5px] font-medium transition-colors ${
                        checked
                          ? "border-[var(--accent-border)] bg-[var(--accent-tint)] text-[var(--accent-active)]"
                          : "border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-secondary)] hover:border-[var(--border-strong)]"
                      }`}
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => toggleRunId(r.run_id)}
                        className="vk-checkbox"
                      />
                      <span className="truncate">
                        {r.run_id}{" "}
                        <span className="font-normal text-[var(--text-muted)]">
                          ({(r.total_time_ms / 1000).toFixed(3)}s)
                        </span>
                      </span>
                    </label>
                  );
                })}
              </div>
            )}
          </div>

          <div className="divide-y divide-[var(--border-subtle)]">
            {visibleHyps.map((hyp) => {
              const vm = VERDICT_META[hyp.status];
              const VerdictIcon = vm.icon;
              const ev = hyp.evaluation_summary;
              const hasVerdict = typeof ev.observed_effect_ms === "number";
              const exitPreserved =
                ev.exit_speed_preserved === true || ev.exit_speed_preserved === 1;
              const observedMs = Number(ev.observed_effect_ms ?? 0);
              const thresholdMs = Number(ev.required_threshold_ms ?? 0);
              const barMax = Math.max(1, observedMs, thresholdMs * 1.35);
              const observedPct = Math.min(100, Math.max(0, (observedMs / barMax) * 100));
              const thresholdPct = Math.min(100, Math.max(0, (thresholdMs / barMax) * 100));

              return (
                <article key={hyp.hypothesis_id} className="py-5 first:pt-4 last:pb-1">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-[11.5px] font-semibold text-[var(--accent)]">
                        {segmentLabel(hyp.segment_id)}
                      </span>
                      <span className={`vk-chip ${vm.style}`}>
                        <VerdictIcon className="h-3 w-3" aria-hidden="true" />
                        {vm.label}
                      </span>
                      <span className="font-mono text-[10px] tabular-nums text-[var(--text-muted)]">
                        est. {hyp.expected_gain_ms_low.toFixed(0)}–{hyp.expected_gain_ms_high.toFixed(0)} ms
                      </span>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      {onNarrateHypothesis && (
                        <button
                          type="button"
                          disabled={narratingHypothesisId === hyp.hypothesis_id}
                          onClick={() => onNarrateHypothesis(hyp.hypothesis_id, false)}
                          className="vk-btn vk-btn-accent vk-btn-sm"
                        >
                          <Sparkles strokeWidth={1.8} className="h-3.5 w-3.5" aria-hidden="true" />
                          {narratingHypothesisId === hyp.hypothesis_id
                            ? "Queueing…"
                            : hasVerdict
                              ? "Explain outcome"
                              : "Explain hypothesis"}
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={selectedFollowups.length === 0 || verifyMut.isPending}
                        onClick={() => handleVerify(hyp.hypothesis_id)}
                        className="vk-btn vk-btn-primary vk-btn-sm"
                      >
                        <PlayCircle strokeWidth={1.8} className="h-3.5 w-3.5" aria-hidden="true" />
                        {verifyMut.isPending ? "Verifying…" : "Verify hypothesis"}
                      </button>
                    </div>
                  </div>

                  <p className="vk-prose mt-2.5 max-w-[70ch] text-[12.5px] font-medium leading-relaxed text-[var(--text-primary)]">
                    {hyp.statement}
                  </p>
                  <p className="vk-prose mt-1 max-w-[70ch] text-[11.5px] leading-relaxed text-[var(--text-secondary)]">
                    <strong className="font-semibold text-[var(--text-primary)]">Drill:</strong>{" "}
                    {hyp.recommended_drill}
                  </p>

                  <div className="vk-scroll-x mt-3" role="region" aria-label="Hypothesis targets" tabIndex={0}>
                    <table className="vk-table min-w-[520px]">
                      <thead>
                        <tr>
                          <th>Metric</th>
                          <th>Predicate</th>
                          <th>Target</th>
                          <th>Baseline</th>
                        </tr>
                      </thead>
                      <tbody>
                        {hyp.target_predicates.map((p) => (
                          <tr key={p.metric_key}>
                            <td className="font-mono font-semibold text-[var(--accent)]">
                              {p.metric_key}
                            </td>
                            <td>{p.operator}</td>
                            <td className="font-mono tabular-nums">
                              {p.target_low}
                              {p.target_high !== null ? `..${p.target_high}` : ""} {p.unit}
                            </td>
                            <td className="font-mono tabular-nums">
                              {p.baseline_value} {p.unit}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>

                  {hasVerdict && (
                    <div className="vk-inset-flat mt-3.5 p-3.5">
                      <div className="mb-3">
                        <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2 text-[10.5px] font-medium text-[var(--text-muted)]">
                          <span>Observed gain vs empirical 95% threshold</span>
                          <span className="font-mono tabular-nums text-[var(--text-primary)]">
                            {observedMs.toFixed(1)} ms / {thresholdMs.toFixed(2)} ms min
                          </span>
                        </div>
                        <div className="relative h-1.5 w-full overflow-hidden rounded-full bg-[var(--bg-subtle)]">
                          <div
                            className={`h-full rounded-full ${
                              observedMs >= thresholdMs
                                ? "bg-[var(--success)]"
                                : "bg-[var(--danger)]"
                            }`}
                            style={{ width: `${observedPct.toFixed(1)}%` }}
                          />
                          <div
                            aria-hidden="true"
                            className="absolute inset-y-0 w-0.5 bg-[var(--text-primary)]"
                            style={{ left: `${thresholdPct.toFixed(1)}%` }}
                          />
                        </div>
                      </div>

                      <dl className="grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-3">
                        <div>
                          <dt className="vk-stat-label">Adhered runs</dt>
                          <dd className="vk-stat-value mt-0.5">
                            {String(ev.adhered_runs)} / {String(ev.followup_valid_runs)}
                          </dd>
                        </div>
                        <div>
                          <dt className="vk-stat-label">Observed gain</dt>
                          <dd
                            className={`vk-stat-value mt-0.5 ${
                              observedMs > 0
                                ? "text-[var(--perf-positive)]"
                                : "text-[var(--perf-negative)]"
                            }`}
                          >
                            {observedMs.toFixed(1)} ms
                          </dd>
                        </div>
                        <div>
                          <dt className="vk-stat-label">Required threshold</dt>
                          <dd className="vk-stat-value mt-0.5">{thresholdMs.toFixed(2)} ms</dd>
                        </div>
                        <div>
                          <dt className="vk-stat-label">Baseline noise (95%)</dt>
                          <dd className="vk-stat-value mt-0.5 font-normal">
                            {Number(ev.baseline_noise_95_ms).toFixed(2)} ms{" "}
                            <span className="text-[var(--text-muted)]">
                              ({String(ev.noise_source)})
                            </span>
                          </dd>
                        </div>
                        <div>
                          <dt className="vk-stat-label">Min practical effect</dt>
                          <dd className="vk-stat-value mt-0.5 font-normal">
                            {Number(ev.minimum_practical_effect_ms).toFixed(1)} ms
                          </dd>
                        </div>
                        <div>
                          <dt className="vk-stat-label">Exit speed preserved</dt>
                          <dd
                            className={`vk-stat-value mt-0.5 ${
                              exitPreserved
                                ? "text-[var(--perf-positive)]"
                                : "text-[var(--perf-negative)]"
                            }`}
                          >
                            {exitPreserved ? "YES" : "NO"}{" "}
                            <span className="font-normal text-[var(--text-muted)]">
                              ({Number(ev.adhered_exit_speed_kmh ?? 0).toFixed(1)} vs{" "}
                              {Number(ev.baseline_exit_speed_kmh ?? 0).toFixed(1)} km/h)
                            </span>
                          </dd>
                        </div>
                      </dl>
                    </div>
                  )}

                  {onNarrateHypothesis && narrationsByHypothesis[hyp.hypothesis_id]?.[0] && (
                    <NarratorCard
                      record={narrationsByHypothesis[hyp.hypothesis_id][0]}
                      onRegenerate={(force) => onNarrateHypothesis(hyp.hypothesis_id, force)}
                      isPending={narratingHypothesisId === hyp.hypothesis_id}
                    />
                  )}
                </article>
              );
            })}
          </div>
        </div>
      )}
    </section>
  );
}
