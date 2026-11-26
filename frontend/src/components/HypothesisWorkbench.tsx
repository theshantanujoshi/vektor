import { useEffect, useState } from "react";
import { CheckCircle2, FlaskConical, HelpCircle, PlayCircle, XCircle } from "lucide-react";
import { ApiClientError } from "../api/client";
import { useSeedSyntheticMutation, useVerifyMutation } from "../api/queries";
import type { CoachingHypothesis, RunSummaryDTO } from "../types/runlens";

interface HypothesisWorkbenchProps {
  hypotheses: CoachingHypothesis[];
  comparablePlayerRuns: RunSummaryDTO[];
  selectedSegmentId: string | null;
}

const VERDICT_META: Record<
  CoachingHypothesis["status"],
  { label: string; style: string }
> = {
  proposed: { label: "PROPOSED", style: "border-slate-600 bg-slate-800 text-slate-200" },
  testing: { label: "TESTING", style: "border-sky-600 bg-sky-950 text-sky-200" },
  supported: { label: "SUPPORTED", style: "border-emerald-600 bg-emerald-950 text-emerald-200" },
  refuted: { label: "REFUTED", style: "border-rose-600 bg-rose-950 text-rose-200" },
  not_executed: {
    label: "NOT_EXECUTED",
    style: "border-amber-600 bg-amber-950 text-amber-200",
  },
  inconclusive: {
    label: "INCONCLUSIVE",
    style: "border-slate-500 bg-slate-800 text-slate-300",
  },
};

export function HypothesisWorkbench({
  hypotheses,
  comparablePlayerRuns,
  selectedSegmentId,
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
    // Keep only still-existing runs in selection.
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
      className="rounded border border-slate-800 bg-[#111822] p-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2.5">
        <div>
          <h3 className="text-sm font-semibold text-slate-100">
            Falsifiable Hypothesis &amp; Follow-up Verification
          </h3>
          <p className="text-xs text-slate-400">
            Select subsequent runs (uploaded or simulated) to test behavior adherence &amp; empirical
            95% noise threshold.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={() => handleGenerateFollowup("followup_complied")}
            disabled={seedMut.isPending}
            className="inline-flex items-center gap-1 rounded border border-emerald-700/70 bg-emerald-950/50 px-2.5 py-1 text-xs font-medium text-emerald-200 hover:bg-emerald-900/60"
          >
            <FlaskConical className="h-3 w-3" aria-hidden="true" />
            Practice: Complied
          </button>
          <button
            type="button"
            onClick={() => handleGenerateFollowup("followup_not_executed")}
            disabled={seedMut.isPending}
            className="rounded border border-amber-700/70 bg-amber-950/40 px-2.5 py-1 text-xs text-amber-200 hover:bg-amber-900/50"
          >
            Practice: Not Executed
          </button>
          <button
            type="button"
            onClick={() => handleGenerateFollowup("followup_refuted_line")}
            disabled={seedMut.isPending}
            className="rounded border border-rose-700/70 bg-rose-950/40 px-2.5 py-1 text-xs text-rose-200 hover:bg-rose-900/50"
          >
            Practice: Refuted Line
          </button>
        </div>
      </div>

      {errorMsg && (
        <div
          role="alert"
          className="mt-2 rounded border border-rose-700 bg-rose-950/60 p-2 text-xs text-rose-200"
        >
          {errorMsg}
        </div>
      )}

      {displayHyps.length === 0 ? (
        <div role="status" className="py-6 text-center text-xs text-slate-400">
          No coaching hypotheses generated for this run yet.
        </div>
      ) : (
        <div className="mt-3 space-y-3">
          <div className="rounded border border-slate-800 bg-[#0d131b] p-2.5">
            <div className="mb-1.5 text-xs font-medium text-slate-300">
              Subsequent Runs to Test ({selectedFollowups.length} selected)
            </div>
            <div className="flex flex-wrap gap-2">
              {comparablePlayerRuns.map((r) => {
                const checked = selectedFollowups.includes(r.run_id);
                return (
                  <label
                    key={r.run_id}
                    className={`inline-flex cursor-pointer items-center gap-1.5 rounded border px-2 py-1 font-mono text-[11px] ${
                      checked
                        ? "border-sky-500 bg-sky-950/50 text-sky-200"
                        : "border-slate-700 bg-slate-900 text-slate-300"
                    }`}
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleRunId(r.run_id)}
                    />
                    {r.run_id} ({(r.total_time_ms / 1000).toFixed(3)}s)
                  </label>
                );
              })}
            </div>
          </div>

          {displayHyps.map((hyp) => {
            const vm = VERDICT_META[hyp.status];
            const ev = hyp.evaluation_summary;
            const hasVerdict = typeof ev.observed_effect_ms === "number";
            const exitPreserved =
              ev.exit_speed_preserved === true || ev.exit_speed_preserved === 1;

            return (
              <article
                key={hyp.hypothesis_id}
                className="rounded border border-slate-800 bg-[#0d131b] p-3"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-xs font-semibold text-sky-300">
                      {hyp.segment_id}
                    </span>
                    <span
                      className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] font-semibold ${vm.style}`}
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
                    <span className="font-mono text-[11px] text-slate-400">
                      est. {hyp.expected_gain_ms_low.toFixed(0)}–{hyp.expected_gain_ms_high.toFixed(0)}{" "}
                      ms
                    </span>
                  </div>

                  <button
                    type="button"
                    disabled={selectedFollowups.length === 0 || verifyMut.isPending}
                    onClick={() => handleVerify(hyp.hypothesis_id)}
                    className="inline-flex items-center gap-1 rounded bg-emerald-600 px-3 py-1 text-xs font-medium text-white hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    <PlayCircle className="h-3.5 w-3.5" aria-hidden="true" />
                    {verifyMut.isPending ? "Verifying..." : "Verify Hypothesis"}
                  </button>
                </div>

                <p className="mt-2 text-xs text-slate-200">{hyp.statement}</p>
                <p className="mt-1 text-xs text-slate-400">
                  <strong className="text-slate-300">Drill:</strong> {hyp.recommended_drill}
                </p>

                <div className="mt-2 overflow-x-auto">
                  <table className="w-full border-collapse text-left font-mono text-[11px] text-slate-300">
                    <thead>
                      <tr className="border-b border-slate-800 text-slate-400">
                        <th className="py-1 pr-3">Metric</th>
                        <th className="py-1 pr-3">Predicate</th>
                        <th className="py-1 pr-3">Target</th>
                        <th className="py-1">Baseline</th>
                      </tr>
                    </thead>
                    <tbody>
                      {hyp.target_predicates.map((p) => (
                        <tr key={p.metric_key} className="border-b border-slate-800/50">
                          <td className="py-1 pr-3 text-sky-300">{p.metric_key}</td>
                          <td className="py-1 pr-3">{p.operator}</td>
                          <td className="py-1 pr-3">
                            {p.target_low}
                            {p.target_high !== null ? `..${p.target_high}` : ""} {p.unit}
                          </td>
                          <td className="py-1">
                            {p.baseline_value} {p.unit}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {hasVerdict && (
                  <div className="mt-3 grid grid-cols-2 gap-2 rounded border border-slate-700/80 bg-[#0b1017] p-2.5 font-mono text-[11px] sm:grid-cols-3">
                    <div>
                      <div className="text-slate-400">Adhered Runs</div>
                      <div className="text-sm font-semibold text-slate-100">
                        {String(ev.adhered_runs)} / {String(ev.followup_valid_runs)}
                      </div>
                    </div>
                    <div>
                      <div className="text-slate-400">Observed Gain</div>
                      <div className="text-sm font-semibold text-emerald-300">
                        {Number(ev.observed_effect_ms).toFixed(1)} ms
                      </div>
                    </div>
                    <div>
                      <div className="text-slate-400">Required Threshold</div>
                      <div className="text-sm font-semibold text-slate-100">
                        {Number(ev.required_threshold_ms).toFixed(2)} ms
                      </div>
                    </div>
                    <div>
                      <div className="text-slate-400">Baseline Noise (95%)</div>
                      <div className="text-slate-200">
                        {Number(ev.baseline_noise_95_ms).toFixed(2)} ms ({String(ev.noise_source)})
                      </div>
                    </div>
                    <div>
                      <div className="text-slate-400">Min Practical Effect</div>
                      <div className="text-slate-200">
                        {Number(ev.minimum_practical_effect_ms).toFixed(1)} ms
                      </div>
                    </div>
                    <div>
                      <div className="text-slate-400">Exit Speed Preserved</div>
                      <div className={exitPreserved ? "text-emerald-300" : "text-rose-300"}>
                        {exitPreserved ? "YES" : "NO"} (
                        {Number(ev.adhered_exit_speed_kmh ?? 0).toFixed(1)} vs{" "}
                        {Number(ev.baseline_exit_speed_kmh ?? 0).toFixed(1)} km/h)
                      </div>
                    </div>
                  </div>
                )}
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
