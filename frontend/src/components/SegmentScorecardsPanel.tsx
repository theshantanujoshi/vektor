import type { SegmentOutcome } from "../types/runlens";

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
    <section
      aria-label="Segment performance scorecards"
      className="rounded border border-slate-800 bg-[#111822] p-3"
    >
      <div className="mb-2 flex items-center justify-between">
        <h3 className="text-sm font-semibold text-slate-100">Segment Scorecards</h3>
        <span className="text-xs text-slate-400">
          Click a segment to highlight across map, telemetry charts &amp; attributions
        </span>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-left font-mono text-xs text-slate-300">
          <thead>
            <tr className="border-b border-slate-800 text-[11px] text-slate-400">
              <th className="py-1.5 pr-3">Segment</th>
              <th className="py-1.5 pr-3">Kind</th>
              <th className="py-1.5 pr-3">Elapsed</th>
              <th className="py-1.5 pr-3">Entry / Min / Exit (km/h)</th>
              <th className="py-1.5 pr-3">Brake Overlap</th>
              <th className="py-1.5 pr-3">Full Throttle</th>
              <th className="py-1.5 pr-3">Mean |Lat|</th>
              <th className="py-1.5">Status</th>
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
                  onClick={() => onSelectSegment(seg.segment_id)}
                  className={`cursor-pointer border-b border-slate-800/60 transition ${
                    selected ? "bg-sky-950/40 text-slate-100" : "hover:bg-slate-900/70"
                  }`}
                >
                  <td className="py-1.5 pr-3 font-semibold text-sky-300">{seg.segment_id}</td>
                  <td className="py-1.5 pr-3 text-slate-400">{seg.segment_kind}</td>
                  <td className="py-1.5 pr-3 tabular-nums">{seg.elapsed_ms.toFixed(0)} ms</td>
                  <td className="py-1.5 pr-3 tabular-nums">
                    {seg.entry_speed_kmh.toFixed(1)} / {seg.min_speed_kmh.toFixed(1)} /{" "}
                    {seg.exit_speed_kmh.toFixed(1)}
                  </td>
                  <td className="py-1.5 pr-3 tabular-nums">{brakeOverlap.toFixed(0)} ms</td>
                  <td className="py-1.5 pr-3 tabular-nums">{throttleRatio.toFixed(0)}%</td>
                  <td className="py-1.5 pr-3 tabular-nums">
                    {seg.mean_abs_lateral_offset_m.toFixed(2)} m
                  </td>
                  <td className="py-1.5">
                    <span
                      className={`rounded px-1.5 py-0.5 text-[10px] ${
                        seg.valid_segment
                          ? "bg-emerald-950/70 text-emerald-300"
                          : "bg-rose-950/70 text-rose-300"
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
