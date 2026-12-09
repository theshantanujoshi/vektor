import { segmentLabel } from "./segmentLabel";
import "./comparison.css";
import type { SegmentOutcome } from "../types/vektor";

interface SegmentScorecardsPanelProps {
  outcomes: SegmentOutcome[];
  selectedSegmentId: string | null;
  onSelectSegment: (segmentId: string) => void;
}

export function SegmentScorecardsPanel({
  outcomes,
  selectedSegmentId,
  onSelectSegment,
}: SegmentScorecardsPanelProps) {
  if (outcomes.length === 0) return null;

  return (
    <section aria-label="Segment performance scorecards" className="analysis-section">
      <div className="vk-card-header">
        <div>
          <h2>Segment times</h2>
          <p className="vk-card-subtitle">
            Select a split to inspect the same stretch of track in the map and traces.
          </p>
        </div>
        <span className="segment-count">
          {outcomes.length} segments
        </span>
      </div>

      <div className="vk-scroll-x mt-3" role="region" aria-label="Segment timing sheet" tabIndex={0}>
        <table className="vk-table segment-table min-w-[760px]" aria-label="Segment execution metrics">
          <thead>
            <tr>
              <th scope="col">Segment</th>
              <th scope="col">Type</th>
              <th scope="col" className="text-right">Elapsed</th>
              <th scope="col" className="text-right">Entry / min / exit (km/h)</th>
              <th scope="col" className="text-right">Brake overlap</th>
              <th scope="col" className="text-right">Full throttle</th>
              <th scope="col" className="text-right">Mean |lat|</th>
              <th scope="col" className="text-right">Status</th>
            </tr>
          </thead>
          <tbody>
            {outcomes.map((seg) => {
              const selected = selectedSegmentId === seg.segment_id;
              const brakeOverlap = seg.metrics.brake_overlap_ms;
              const throttleRatio = seg.metrics.throttle_ratio;
              return (
                <tr
                  key={seg.outcome_id}
                  data-selected={selected}
                  onClick={() => onSelectSegment(seg.segment_id)}
                  className={`cursor-pointer ${selected ? "" : "hover:bg-[var(--bg-well)]"}`}
                >
                  <td className="pr-4">
                    <div className="flex items-center gap-2.5">
                      <button
                        type="button"
                        aria-pressed={selected}
                        title={seg.segment_id}
                        onClick={(e) => {
                          e.stopPropagation();
                          onSelectSegment(seg.segment_id);
                        }}
                        className={`font-mono text-[11px] font-semibold hover:underline ${
                          selected ? "text-[var(--accent)]" : "text-[var(--text-primary)]"
                        }`}
                      >
                        {segmentLabel(seg.segment_id)}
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
                    {brakeOverlap === undefined ? "—" : `${brakeOverlap.toFixed(0)} ms`}
                  </td>
                  <td className="pr-4 text-right font-mono tabular-nums">
                    {throttleRatio === undefined ? "—" : `${(throttleRatio * 100).toFixed(0)}%`}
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
                      {seg.valid_segment ? "Valid" : `Invalid · ${seg.incident_count}`}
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
