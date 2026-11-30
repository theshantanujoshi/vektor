import { ArrowUpRight, CornerDownLeft, CornerDownRight, Shuffle } from "lucide-react";
import type { SegmentOutcome } from "../types/vektor";

interface SegmentScorecardsPanelProps {
  outcomes: SegmentOutcome[];
  selectedSegmentId: string | null;
  onSelectSegment: (segmentId: string) => void;
}

function SegmentKindBadge({ kind, selected }: { kind: string; selected: boolean }) {
  const Icon =
    kind === "straight"
      ? ArrowUpRight
      : kind === "chicane"
        ? Shuffle
        : kind.includes("right")
          ? CornerDownRight
          : CornerDownLeft;
  return (
    <span
      className={`inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-[6px] border ${
        selected
          ? "border-[var(--accent-border)] bg-[var(--accent-tint)] text-[var(--accent)]"
          : "border-[var(--border-subtle)] bg-[var(--bg-well)] text-[var(--text-muted)]"
      }`}
    >
      <Icon strokeWidth={1.7} className="h-3.5 w-3.5" aria-hidden="true" />
    </span>
  );
}

export function SegmentScorecardsPanel({
  outcomes,
  selectedSegmentId,
  onSelectSegment,
}: SegmentScorecardsPanelProps) {
  if (outcomes.length === 0) return null;

  return (
    <section aria-label="Segment performance scorecards" className="vk-card p-5">
      <div className="vk-card-header">
        <div>
          <span className="vk-eyebrow">Segment Scorecards</span>
          <h2 className="vk-card-title mt-1">Per-segment execution</h2>
          <p className="vk-card-subtitle">
            Select a segment to synchronize the map, plots, attributions, and hypotheses.
          </p>
        </div>
        <span className="vk-chip vk-chip-neutral font-mono font-medium">
          {outcomes.length} segments
        </span>
      </div>

      <div className="vk-scroll-x mt-3">
        <table className="vk-table min-w-[780px]" aria-label="Segment execution metrics">
          <thead>
            <tr>
              <th>Segment</th>
              <th>Type</th>
              <th className="text-right">Elapsed</th>
              <th className="text-right">Entry / min / exit (km/h)</th>
              <th className="text-right">Brake overlap</th>
              <th className="text-right">Full throttle</th>
              <th className="text-right">Mean |lat|</th>
              <th className="text-right">Status</th>
            </tr>
          </thead>
          <tbody>
            {outcomes.map((seg) => {
              const selected = selectedSegmentId === seg.segment_id;
              const brakeOverlap = seg.metrics.brake_overlap_ms ?? 0;
              const throttleRatio = (seg.metrics.throttle_ratio ?? 0) * 100;
              return (
                <tr
                  key={seg.outcome_id}
                  data-selected={selected}
                  onClick={() => onSelectSegment(seg.segment_id)}
                  className={`cursor-pointer ${selected ? "" : "hover:bg-[var(--bg-well)]"}`}
                >
                  <td className="pr-4">
                    <div className="flex items-center gap-2.5">
                      <SegmentKindBadge kind={seg.segment_kind} selected={selected} />
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          onSelectSegment(seg.segment_id);
                        }}
                        className={`font-mono text-[11px] font-semibold hover:underline ${
                          selected ? "text-[var(--accent)]" : "text-[var(--text-primary)]"
                        }`}
                      >
                        {seg.segment_id}
                      </button>
                    </div>
                  </td>
                  <td className="pr-4 capitalize">{seg.segment_kind}</td>
                  <td className="pr-4 text-right font-mono font-medium tabular-nums text-[var(--text-primary)]">
                    {seg.elapsed_ms.toFixed(0)} ms
                  </td>
                  <td className="pr-4 text-right font-mono tabular-nums">
                    {seg.entry_speed_kmh.toFixed(1)} / {seg.min_speed_kmh.toFixed(1)} /{" "}
                    {seg.exit_speed_kmh.toFixed(1)}
                  </td>
                  <td className="pr-4 text-right font-mono tabular-nums">
                    {brakeOverlap.toFixed(0)} ms
                  </td>
                  <td className="pr-4 text-right font-mono tabular-nums">
                    {throttleRatio.toFixed(0)}%
                  </td>
                  <td className="pr-4 text-right font-mono tabular-nums">
                    {seg.mean_abs_lateral_offset_m.toFixed(2)} m
                  </td>
                  <td className="text-right">
                    <span
                      className={`vk-chip ${
                        seg.valid_segment ? "vk-chip-success" : "vk-chip-danger"
                      }`}
                    >
                      {seg.valid_segment ? "VALID" : `INVALID · ${seg.incident_count}`}
                    </span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="mt-2 text-[10px] text-[var(--text-faint)] sm:hidden">
        Scroll horizontally to view all segment metrics.
      </p>
    </section>
  );
}
