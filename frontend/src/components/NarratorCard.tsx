import { AlertTriangle, CheckCircle2, Loader2, RefreshCw, Sparkles } from "lucide-react";
import { readableText } from "./displayLabels";
import { segmentLabel } from "./segmentLabel";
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
        cls: "vk-chip-accent",
      }
    : isReady
      ? {
          label: record.model_id ? `Grounded · ${record.model_id}` : "Grounded",
          cls: "vk-chip-success",
        }
      : record.status === "fallback"
        ? {
            label: "Validation fallback",
            cls: "vk-chip-warning",
          }
        : record.status === "unavailable"
          ? {
              label: "Model unavailable",
              cls: "vk-chip-neutral",
            }
          : {
              label: "Narration failed",
              cls: "vk-chip-danger",
            };

  return (
    <div className="mt-3.5 rounded-[var(--radius-control)] border border-[var(--border-subtle)] bg-[var(--bg-well)] p-3.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-[0.07em] text-[var(--text-muted)]">
            <Sparkles className="h-3 w-3 text-[var(--accent)]" aria-hidden="true" />
            Local Coach explanation
          </span>
          <span className={`vk-chip ${statusMeta.cls}`} role={isActive ? "status" : undefined}>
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
            <span className="font-mono text-[9.5px] tabular-nums text-[var(--text-faint)]">
              {(record.latency_ms / 1000).toFixed(2)}s
            </span>
          )}
          {record.is_stale && <span className="vk-chip vk-chip-warning">Outdated</span>}
        </div>

        {(record.is_stale || isRetryableFailure || isReady) && !isActive && (
          <button
            type="button"
            disabled={isPending}
            onClick={() => onRegenerate(true)}
            className="vk-btn vk-btn-secondary vk-btn-xs"
          >
            <RefreshCw className="h-3 w-3" aria-hidden="true" />
            {isRetryableFailure ? "Retry" : "Regenerate"}
          </button>
        )}
      </div>

      <p className="mt-1.5 text-[10px] text-[var(--text-muted)]">
        Measured by Vektor’s deterministic analysis · explanation is generated, never the source of
        the measurement.
      </p>

      {isActive ? (
        <p className="mt-2.5 text-[11.5px] text-[var(--text-secondary)]" role="status">
          Synthesizing a grounded explanation from deterministic evidence…
        </p>
      ) : isReady && isRunDebriefOutput(record) ? (
        <div className="mt-3 space-y-2.5 text-[11.5px] text-[var(--text-secondary)]">
          <div className="text-[12.5px] font-semibold text-[var(--text-primary)]">
            {readableText(record.structured_output.headline)}
          </div>
          <p className="vk-prose max-w-[72ch] leading-relaxed">
            {readableText(record.structured_output.causal_summary)}
          </p>
          {record.structured_output.priority_actions.length > 0 && (
            <ul className="space-y-1.5 border-t border-[var(--border-subtle)] pt-2">
              {record.structured_output.priority_actions.map((cue, idx) => (
                <li key={`${segmentLabel(cue.segment_id)}-${idx}`} className="flex flex-wrap items-baseline gap-2">
                  <span className="vk-chip vk-chip-accent font-mono">{segmentLabel(cue.segment_id)}</span>
                  <span className="text-[var(--text-primary)]">{readableText(cue.action)}</span>
                  <span className="font-mono text-[10px] text-[var(--text-muted)]">
                    ({readableText(cue.target_summary)})
                  </span>
                </li>
              ))}
            </ul>
          )}
          {record.structured_output.alternative_caveat && (
            <p className="vk-alert vk-alert-warning px-2.5 py-1.5 text-[10.5px]">
              <span>
                <strong className="font-semibold">Alternative:</strong>{" "}
                {readableText(record.structured_output.alternative_caveat)}
              </span>
            </p>
          )}
          <p className="text-[10px] text-[var(--text-muted)]">
            {readableText(record.structured_output.confidence_note)}
          </p>
        </div>
      ) : isReady && isHypothesisVerifyOutput(record) ? (
        <div className="mt-3 space-y-2 text-[11.5px] text-[var(--text-secondary)]">
          <div className="text-[12.5px] font-semibold text-[var(--text-primary)]">
            {readableText(record.structured_output.headline)}
          </div>
          <p className="vk-prose max-w-[72ch] leading-relaxed">
            {readableText(record.structured_output.verdict_explanation)}
          </p>
          <p className="vk-prose max-w-[72ch]">
            <strong className="font-semibold text-[var(--text-primary)]">Evidence:</strong>{" "}
            {readableText(record.structured_output.evidence_breakdown)}
          </p>
          <p className="vk-prose max-w-[72ch]">
            <strong className="font-semibold text-[var(--text-primary)]">Next step:</strong>{" "}
            {readableText(record.structured_output.next_step)}
          </p>
          {record.structured_output.caveat && (
            <p className="text-[10px] text-[var(--text-muted)]">
              {readableText(record.structured_output.caveat)}
            </p>
          )}
        </div>
      ) : (
        <div className="mt-2.5 space-y-2 text-[11.5px] text-[var(--text-secondary)]">
          <p className="text-[10.5px] font-medium text-[var(--warning)]">
            {record.status === "fallback"
              ? "Deterministic fallback — the model did not produce a grounded explanation."
              : "Deterministic explanation shown below."}
          </p>
          {record.error_message && (
            <p className="text-[10.5px] text-[var(--warning)]">
              {record.error_code ? `${record.error_code}: ` : ""}
              {record.error_message}
            </p>
          )}
          <pre className="whitespace-pre-wrap rounded-[6px] border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-2.5 font-sans text-[11px] leading-relaxed text-[var(--text-secondary)]">
            {readableText(record.deterministic_markdown || record.rendered_markdown)}
          </pre>
        </div>
      )}
    </div>
  );
}
