import { ArrowUpRight, CornerDownLeft, CornerDownRight, Shuffle } from "lucide-react";
import type { SegmentOutcome } from "../types/runlens";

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
      className={`inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full border ${
        selected
          ? "border-[#CFD6FC] bg-[#EEF1FF] text-[#4B5CE7]"
          : "border-[#E6E8EE] bg-[#F8F9FB] text-[#4B5563]"
      }`}
    >
      <Icon strokeWidth={1.65} className="h-3.5 w-3.5" aria-hidden="true" />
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
    <section
      aria-label="Segment performance scorecards"
      className="rl-card p-5"
    >
      <div className="mb-3.5 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-[15px] font-semibold tracking-[-0.01em] text-[#111827]">
            Segment Scorecards
          </h2>
          <p className="mt-0.5 text-xs text-[#5C6470]">
            Click a segment to highlight across map, charts, attributions, and hypotheses.
          </p>
        </div>
        <span className="rounded-full bg-[#F4F5F7] px-2.5 py-0.5 font-mono text-[11px] font-medium tabular-nums text-[#4B5563]">
          {outcomes.length} segments
        </span>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-left text-xs text-[#111827]">
          <thead>
            <tr className="border-b border-[#E6E8EE] text-[11px] font-semibold uppercase tracking-[0.05em] text-[#5C6470]">
              <th className="py-2 pr-4">Segment</th>
              <th className="py-2 pr-4">Type</th>
              <th className="py-2 pr-4 text-right">Elapsed</th>
              <th className="py-2 pr-4 text-right">Entry / Min / Exit (km/h)</th>
              <th className="py-2 pr-4 text-right">Brake Overlap</th>
              <th className="py-2 pr-4 text-right">Full Throttle</th>
              <th className="py-2 pr-4 text-right">Mean |Lat|</th>
              <th className="py-2 text-right">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#F1F3F6]">
            {outcomes.map((seg) => {
              const selected = selectedSegmentId === seg.segment_id;
              const brakeOverlap = seg.metrics.brake_overlap_ms ?? 0;
              const throttleRatio = (seg.metrics.throttle_ratio ?? 0) * 100;
              return (
                <tr
                  key={seg.outcome_id}
                  onClick={() => onSelectSegment(seg.segment_id)}
                  className={`cursor-pointer transition-colors ${
                    selected ? "bg-[#EEF1FF]/60" : "hover:bg-[#F8F9FB]"
                  }`}
                >
                  <td className="py-2.5 pr-4">
                    <div className="flex items-center gap-2.5">
                      <SegmentKindBadge kind={seg.segment_kind} selected={selected} />
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          onSelectSegment(seg.segment_id);
                        }}
                        className={`font-mono text-xs font-semibold hover:underline ${
                          selected ? "text-[#4B5CE7]" : "text-[#111827]"
                        }`}
                      >
                        {seg.segment_id}
                      </button>
                    </div>
                  </td>
                  <td className="py-2.5 pr-4 capitalize text-[#4B5563]">{seg.segment_kind}</td>
                  <td className="py-2.5 pr-4 text-right font-mono font-medium tabular-nums">
                    {seg.elapsed_ms.toFixed(0)} ms
                  </td>
                  <td className="py-2.5 pr-4 text-right font-mono tabular-nums text-[#374151]">
                    {seg.entry_speed_kmh.toFixed(1)} / {seg.min_speed_kmh.toFixed(1)} /{" "}
                    {seg.exit_speed_kmh.toFixed(1)}
                  </td>
                  <td className="py-2.5 pr-4 text-right font-mono tabular-nums text-[#374151]">
                    {brakeOverlap.toFixed(0)} ms
                  </td>
                  <td className="py-2.5 pr-4 text-right font-mono tabular-nums text-[#374151]">
                    {throttleRatio.toFixed(0)}%
                  </td>
                  <td className="py-2.5 pr-4 text-right font-mono tabular-nums text-[#374151]">
                    {seg.mean_abs_lateral_offset_m.toFixed(2)} m
                  </td>
                  <td className="py-2.5 text-right">
                    <span
                      className={`inline-block rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase tracking-[0.04em] ${
                        seg.valid_segment
                          ? "bg-[#ECFDF5] text-[#065F46]"
                          : "bg-[#FFF1F2] text-[#9F1239]"
                      }`}
                    >
                      {seg.valid_segment ? "VALID" : `INVALID (${seg.incident_count} inc)`}
                    </span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}
