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

interface HypothesisWorkbenchProps {
  hypotheses: CoachingHypothesis[];
  comparablePlayerRuns: RunSummaryDTO[];
  selectedSegmentId: string | null;
  narrationsByHypothesis?: Record<string, NarrationRecord[]>;
  onNarrateHypothesis?: (hypothesisId: string, force?: boolean) => void;
  narratingHypothesisId?: string | null;
}

const VERDICT_META: Record<
  CoachingHypothesis["status"],
  { label: string; style: string }
> = {
  proposed: { label: "PROPOSED", style: "border-[#D5D9E2] bg-[#F4F5F7] text-[#374151]" },
  testing: { label: "TESTING", style: "border-[#CFD6FC] bg-[#EEF1FF] text-[#3443C4]" },
  supported: { label: "SUPPORTED", style: "border-[#A7F3D0] bg-[#ECFDF5] text-[#065F46]" },
  refuted: { label: "REFUTED", style: "border-[#FECDD3] bg-[#FFF1F2] text-[#9F1239]" },
  not_executed: {
    label: "NOT_EXECUTED",
    style: "border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]",
  },
  inconclusive: {
    label: "INCONCLUSIVE",
    style: "border-[#D5D9E2] bg-[#F4F5F7] text-[#4B5563]",
  },
};

export function HypothesisWorkbench({
  hypotheses,
  comparablePlayerRuns,
  selectedSegmentId,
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
  const displayHyps = visibleHyps.length > 0 ? visibleHyps : hypotheses;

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
    <section
      aria-label="Falsifiable coaching hypothesis workbench"
      className="vk-card p-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#E6E8EE] pb-3.5">
        <div>
          <h2 className="text-[15px] font-semibold tracking-[-0.01em] text-[#111827]">
            Falsifiable Hypothesis &amp; Follow-up Verification
          </h2>
          <p className="mt-0.5 text-xs text-[#5C6470]">
            Select subsequent runs to test compliance against empirical 95% baseline noise.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={() => handleGenerateFollowup("followup_complied")}
            disabled={seedMut.isPending}
            className="vk-btn inline-flex min-h-[32px] items-center gap-1.5 whitespace-nowrap rounded-full border border-[#A7F3D0] bg-[#ECFDF5] px-3 py-1 text-xs font-medium text-[#065F46] hover:bg-[#D1FAE5] disabled:opacity-50"
          >
            <FlaskConical strokeWidth={1.75} className="h-3.5 w-3.5" aria-hidden="true" />
            Practice: Complied
          </button>
          <button
            type="button"
            onClick={() => handleGenerateFollowup("followup_not_executed")}
            disabled={seedMut.isPending}
            className="vk-btn min-h-[32px] whitespace-nowrap rounded-full border border-[#FDE68A] bg-[#FFFBEB] px-3 py-1 text-xs font-medium text-[#92400E] hover:bg-[#FEF3C7] disabled:opacity-50"
          >
            Practice: Not Executed
          </button>
          <button
            type="button"
            onClick={() => handleGenerateFollowup("followup_refuted_line")}
            disabled={seedMut.isPending}
            className="vk-btn min-h-[32px] whitespace-nowrap rounded-full border border-[#FECDD3] bg-[#FFF1F2] px-3 py-1 text-xs font-medium text-[#9F1239] hover:bg-[#FFE4E6] disabled:opacity-50"
          >
            Practice: Refuted Line
          </button>
        </div>
      </div>

      {errorMsg && (
        <div
          role="alert"
          className="mt-3.5 rounded-lg border border-[#FECDD3] bg-[#FFF1F2] p-3 text-xs text-[#9F1239]"
        >
          {errorMsg}
        </div>
      )}

      {displayHyps.length === 0 ? (
        <div
          role="status"
          className="mt-4 rounded-[10px] border border-dashed border-[#D5D9E2] bg-[#F8F9FB] px-4 py-7 text-center text-xs text-[#4B5563]"
        >
          No coaching hypotheses generated for this run yet.
        </div>
      ) : (
        <div className="mt-4">
          {/* Flat follow-up selector zone separated cleanly by hairline */}
          <div className="border-b border-[#E6E8EE] pb-4">
            <div className="mb-2 flex items-center justify-between text-xs font-medium text-[#374151]">
              <span>Subsequent Runs to Test ({selectedFollowups.length} selected)</span>
              {selectedFollowups.length > 0 && (
                <button
                  type="button"
                  onClick={() => setSelectedFollowups([])}
                  className="text-[11px] font-medium text-[#4B5CE7] hover:underline"
                >
                  Clear selection
                </button>
              )}
            </div>
            {comparablePlayerRuns.length === 0 ? (
              <p className="text-xs text-[#5C6470]">
                Seed a practice scenario above or upload a follow-up run with matching
                comparability context.
              </p>
            ) : (
              <div className="flex flex-wrap gap-2">
                {comparablePlayerRuns.map((r) => {
                  const checked = selectedFollowups.includes(r.run_id);
                  return (
                    <label
                      key={r.run_id}
                      className={`vk-btn inline-flex min-h-[32px] cursor-pointer items-center gap-2 rounded-lg border px-2.5 py-1 font-mono text-[11px] font-medium ${
                        checked
                          ? "border-[#4B5CE7] bg-[#EEF1FF] text-[#1E3A8A]"
                          : "border-[#D5D9E2] bg-white text-[#374151] hover:border-[#9CA3AF]"
                      }`}
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => toggleRunId(r.run_id)}
                        className="h-3.5 w-3.5 rounded border-[#D1D5DB] text-[#4B5CE7]"
                      />
                      <span>
                        {r.run_id} ({(r.total_time_ms / 1000).toFixed(3)}s)
                      </span>
                    </label>
                  );
                })}
              </div>
            )}
          </div>

          {/* Flat hairline-divided hypothesis entries (zero nested cards) */}
          <div className="divide-y divide-[#E6E8EE]">
            {displayHyps.map((hyp) => {
              const vm = VERDICT_META[hyp.status];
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
                      <span className="font-mono text-xs font-semibold text-[#4B5CE7]">
                        {hyp.segment_id}
                      </span>
                      <span
                        className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-[0.04em] ${vm.style}`}
                      >
                        {hyp.status === "supported" ? (
                          <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                        ) : hyp.status === "refuted" ? (
                          <XCircle className="h-3 w-3" aria-hidden="true" />
                        ) : (
                          <HelpCircle className="h-3 w-3" aria-hidden="true" />
                        )}
                        {vm.label}
                      </span>
                      <span className="font-mono text-[11px] tabular-nums text-[#5C6470]">
                        est. {hyp.expected_gain_ms_low.toFixed(0)}–{hyp.expected_gain_ms_high.toFixed(0)}{" "}
                        ms
                      </span>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      {onNarrateHypothesis && (
                        <button
                          type="button"
                          disabled={narratingHypothesisId === hyp.hypothesis_id}
                          onClick={() => onNarrateHypothesis(hyp.hypothesis_id, false)}
                          className="vk-btn inline-flex min-h-[34px] items-center gap-1.5 whitespace-nowrap rounded-full border border-[#CFD6FC] bg-[#EEF1FF] px-3 py-1.5 text-xs font-medium text-[#3443C4] hover:bg-[#E0E7FF] disabled:opacity-50"
                        >
                          <Sparkles strokeWidth={1.75} className="h-3.5 w-3.5" aria-hidden="true" />
                          {narratingHypothesisId === hyp.hypothesis_id
                            ? "Queueing…"
                            : hasVerdict
                              ? "Explain Outcome"
                              : "Explain Hypothesis"}
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={selectedFollowups.length === 0 || verifyMut.isPending}
                        onClick={() => handleVerify(hyp.hypothesis_id)}
                        className="vk-btn inline-flex min-h-[34px] items-center gap-1.5 whitespace-nowrap rounded-full bg-[#111827] px-3.5 py-1.5 text-xs font-medium text-white hover:bg-[#1F2937] disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        <PlayCircle strokeWidth={1.75} className="h-3.5 w-3.5" aria-hidden="true" />
                        {verifyMut.isPending ? "Verifying…" : "Verify Hypothesis"}
                      </button>
                    </div>
                  </div>

                  <p className="vk-prose mt-2.5 max-w-[68ch] text-[13px] font-medium text-[#111827]">
                    {hyp.statement}
                  </p>
                  <p className="vk-prose mt-1 max-w-[68ch] text-xs text-[#4B5563]">
                    <strong className="font-semibold text-[#111827]">Drill:</strong>{" "}
                    {hyp.recommended_drill}
                  </p>

                  <div className="mt-3 overflow-x-auto">
                    <table className="w-full border-collapse text-left font-mono text-[11px] text-[#374151]">
                      <thead>
                        <tr className="border-b border-[#E6E8EE] text-[#5C6470]">
                          <th className="py-1.5 pr-4 font-semibold">Metric</th>
                          <th className="py-1.5 pr-4 font-semibold">Predicate</th>
                          <th className="py-1.5 pr-4 font-semibold">Target</th>
                          <th className="py-1.5 font-semibold">Baseline</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#F1F3F6]">
                        {hyp.target_predicates.map((p) => (
                          <tr key={p.metric_key}>
                            <td className="py-1.5 pr-4 font-semibold text-[#4B5CE7]">
                              {p.metric_key}
                            </td>
                            <td className="py-1.5 pr-4">{p.operator}</td>
                            <td className="py-1.5 pr-4 tabular-nums">
                              {p.target_low}
                              {p.target_high !== null ? `..${p.target_high}` : ""} {p.unit}
                            </td>
                            <td className="py-1.5 tabular-nums">
                              {p.baseline_value} {p.unit}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>

                  {hasVerdict && (
                    <div className="mt-3.5 rounded-[10px] bg-[#F8F9FB] p-3.5">
                      <div className="mb-3">
                        <div className="mb-1.5 flex items-center justify-between text-[11px] font-medium text-[#4B5563]">
                          <span>Observed Gain vs Empirical 95% Threshold</span>
                          <span className="font-mono tabular-nums text-[#111827]">
                            {observedMs.toFixed(1)} ms / {thresholdMs.toFixed(2)} ms min
                          </span>
                        </div>
                        <div className="relative h-2 w-full overflow-hidden rounded-full bg-[#ECEEF2]">
                          <div
                            className={`h-full rounded-full ${
                              observedMs >= thresholdMs ? "bg-[#16A34A]" : "bg-[#E11D48]"
                            }`}
                            style={{ width: `${observedPct.toFixed(1)}%` }}
                          />
                          <div
                            aria-hidden="true"
                            className="absolute inset-y-0 w-0.5 bg-[#111827]"
                            style={{ left: `${thresholdPct.toFixed(1)}%` }}
                          />
                        </div>
                      </div>

                      <div className="grid grid-cols-2 gap-3 font-mono text-[11px] sm:grid-cols-3">
                        <div>
                          <div className="font-sans text-[#5C6470]">Adhered Runs</div>
                          <div className="mt-0.5 text-sm font-semibold tabular-nums text-[#111827]">
                            {String(ev.adhered_runs)} / {String(ev.followup_valid_runs)}
                          </div>
                        </div>
                        <div>
                          <div className="font-sans text-[#5C6470]">Observed Gain</div>
                          <div
                            className={`mt-0.5 text-sm font-semibold tabular-nums ${
                              observedMs > 0 ? "text-[#15803D]" : "text-[#BE123C]"
                            }`}
                          >
                            {observedMs.toFixed(1)} ms
                          </div>
                        </div>
                        <div>
                          <div className="font-sans text-[#5C6470]">Required Threshold</div>
                          <div className="mt-0.5 text-sm font-semibold tabular-nums text-[#111827]">
                            {thresholdMs.toFixed(2)} ms
                          </div>
                        </div>
                        <div>
                          <div className="font-sans text-[#5C6470]">Baseline Noise (95%)</div>
                          <div className="mt-0.5 text-[#374151]">
                            {Number(ev.baseline_noise_95_ms).toFixed(2)} ms ({String(ev.noise_source)})
                          </div>
                        </div>
                        <div>
                          <div className="font-sans text-[#5C6470]">Min Practical Effect</div>
                          <div className="mt-0.5 tabular-nums text-[#374151]">
                            {Number(ev.minimum_practical_effect_ms).toFixed(1)} ms
                          </div>
                        </div>
                        <div>
                          <div className="font-sans text-[#5C6470]">Exit Speed Preserved</div>
                          <div
                            className={`mt-0.5 font-semibold ${
                              exitPreserved ? "text-[#15803D]" : "text-[#BE123C]"
                            }`}
                          >
                            {exitPreserved ? "YES" : "NO"} (
                            {Number(ev.adhered_exit_speed_kmh ?? 0).toFixed(1)} vs{" "}
                            {Number(ev.baseline_exit_speed_kmh ?? 0).toFixed(1)} km/h)
                          </div>
                        </div>
                      </div>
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
