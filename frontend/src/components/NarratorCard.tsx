import { AlertTriangle, CheckCircle2, Loader2, RefreshCw, Sparkles } from "lucide-react";
import type {
  HypothesisVerifyStructuredOutput,
  NarrationRecord,
  RunDebriefStructuredOutput,
} from "../types/vektor";

interface NarratorCardProps {
  record: NarrationRecord;
  onRegenerate: (force: boolean) => void;
  isPending?: boolean;
}

function isRunDebriefOutput(
  record: NarrationRecord,
): record is NarrationRecord & { structured_output: RunDebriefStructuredOutput } {
  return (
    record.scope === "run_debrief" &&
    record.structured_output !== null &&
    typeof record.structured_output === "object" &&
    "causal_summary" in record.structured_output
  );
}

function isHypothesisVerifyOutput(
  record: NarrationRecord,
): record is NarrationRecord & { structured_output: HypothesisVerifyStructuredOutput } {
  return (
    record.scope === "hypothesis_verify" &&
    record.structured_output !== null &&
    typeof record.structured_output === "object" &&
    "verdict_explanation" in record.structured_output
  );
}

export function NarratorCard({ record, onRegenerate, isPending = false }: NarratorCardProps) {
  const isActive = record.status === "queued" || record.status === "running";
  const isReady = record.status === "ready";
  const isRetryableFailure =
    record.status === "fallback" ||
    record.status === "unavailable" ||
    record.status === "failed";

  const statusMeta = isActive
    ? {
        label: record.status === "running" ? "Generating…" : "Queued…",
        cls: "border-[#CFD6FC] bg-[#EEF1FF] text-[#3443C4]",
      }
    : isReady
      ? {
          label: `Grounded · ${record.model_id}`,
          cls: "border-[#A7F3D0] bg-[#ECFDF5] text-[#065F46]",
        }
      : record.status === "fallback"
        ? {
            label: "Validation Fallback",
            cls: "border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]",
          }
        : record.status === "unavailable"
          ? {
              label: "Endpoint / Model Unavailable",
              cls: "border-[#E6E8EE] bg-[#F4F5F7] text-[#374151]",
            }
          : {
              label: "Narration Failed",
              cls: "border-[#FECDD3] bg-[#FFF1F2] text-[#9F1239]",
            };

  return (
    <div className="mt-3.5 rounded-[10px] border border-[#E6E8EE] bg-[#F8F9FB] p-3.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span
            className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${statusMeta.cls}`}
          >
            {isActive ? (
              <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
            ) : isReady ? (
              <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
            ) : (
              <AlertTriangle className="h-3 w-3" aria-hidden="true" />
            )}
            <span>{statusMeta.label}</span>
          </span>

          {record.latency_ms !== null && isReady && (
            <span className="font-mono text-[11px] tabular-nums text-[#5C6470]">
              {(record.latency_ms / 1000).toFixed(2)}s
            </span>
          )}

          {record.is_stale && (
            <span className="inline-flex items-center gap-1 rounded-full border border-[#FDE68A] bg-[#FFFBEB] px-2 py-0.5 text-[11px] font-medium text-[#92400E]">
              Outdated — Regenerate
            </span>
          )}
        </div>

        {(record.is_stale || isRetryableFailure || isReady) && !isActive && (
          <button
            type="button"
            disabled={isPending}
            onClick={() => onRegenerate(true)}
            className="vk-btn inline-flex min-h-[28px] items-center gap-1 rounded-full border border-[#D5D9E2] bg-white px-2.5 py-1 text-[11px] font-medium text-[#374151] hover:bg-[#F2F4F7] disabled:opacity-50"
          >
            <RefreshCw className="h-3 w-3" aria-hidden="true" />
            {isRetryableFailure ? "Retry" : "Regenerate"}
          </button>
        )}
      </div>

      {isActive ? (
        <p className="mt-2.5 text-xs text-[#4B5563]">
          Synthesizing grounded coaching explanation from deterministic M1 evidence…
        </p>
      ) : isReady && isRunDebriefOutput(record) ? (
        <div className="mt-3 space-y-2.5 text-xs text-[#374151]">
          <div className="flex items-start gap-1.5 font-semibold text-[#111827]">
            <Sparkles className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#4B5CE7]" aria-hidden="true" />
            <span>{record.structured_output.headline}</span>
          </div>
          <p className="vk-prose max-w-[72ch] leading-relaxed">
            {record.structured_output.causal_summary}
          </p>
          {record.structured_output.priority_actions.length > 0 && (
            <ul className="space-y-1.5 border-t border-[#E6E8EE] pt-2">
              {record.structured_output.priority_actions.map((cue, idx) => (
                <li key={`${cue.segment_id}-${idx}`} className="flex flex-wrap items-baseline gap-2">
                  <span className="rounded bg-[#EEF1FF] px-1.5 py-0.5 font-mono text-[11px] font-semibold text-[#3443C4]">
                    {cue.segment_id}
                  </span>
                  <span className="text-[#111827]">{cue.action}</span>
                  <span className="font-mono text-[11px] text-[#5C6470]">
                    ({cue.target_summary})
                  </span>
                </li>
              ))}
            </ul>
          )}
          {record.structured_output.alternative_caveat && (
            <p className="rounded-lg border border-[#FDE68A] bg-[#FFFBEB] px-2.5 py-1.5 text-[11px] text-[#92400E]">
              <strong>Alternative:</strong> {record.structured_output.alternative_caveat}
            </p>
          )}
          <p className="text-[11px] text-[#5C6470]">{record.structured_output.confidence_note}</p>
        </div>
      ) : isReady && isHypothesisVerifyOutput(record) ? (
        <div className="mt-3 space-y-2 text-xs text-[#374151]">
          <div className="flex items-start gap-1.5 font-semibold text-[#111827]">
            <Sparkles className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#4B5CE7]" aria-hidden="true" />
            <span>{record.structured_output.headline}</span>
          </div>
          <p className="vk-prose max-w-[72ch] leading-relaxed">
            {record.structured_output.verdict_explanation}
          </p>
          <p className="vk-prose max-w-[72ch] text-[#4B5563]">
            <strong>Evidence:</strong> {record.structured_output.evidence_breakdown}
          </p>
          <p className="vk-prose max-w-[72ch] text-[#111827]">
            <strong>Next Step:</strong> {record.structured_output.next_step}
          </p>
          {record.structured_output.caveat && (
            <p className="text-[11px] text-[#5C6470]">{record.structured_output.caveat}</p>
          )}
        </div>
      ) : (
        <div className="mt-2.5 space-y-2 text-xs text-[#4B5563]">
          {record.error_message && (
            <p className="text-[11px] text-[#92400E]">
              {record.error_code ? `${record.error_code}: ` : ""}
              {record.error_message}
            </p>
          )}
          <pre className="whitespace-pre-wrap rounded-lg border border-[#E6E8EE] bg-white p-2.5 font-sans text-xs leading-relaxed text-[#374151]">
            {record.deterministic_markdown || record.rendered_markdown}
          </pre>
        </div>
      )}
    </div>
  );
}
