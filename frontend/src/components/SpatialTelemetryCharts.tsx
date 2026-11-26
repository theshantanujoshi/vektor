import { useMemo } from "react";
import type { AlignedSeriesDTO, TrackSegment } from "../types/runlens";
import { findNearestGridIndex } from "../hooks/useSyncedProgress";

interface SpatialTelemetryChartsProps {
  aligned: AlignedSeriesDTO;
  segments: TrackSegment[];
  hoveredS: number | null;
  onHoverS: (s: number | null) => void;
  selectedSegmentId: string | null;
  onSelectSegment: (id: string) => void;
}

function buildPolyline(
  sGrid: number[],
  values: number[],
  maxS: number,
  yMin: number,
  yMax: number,
  w: number,
  h: number,
  padL: number,
  padR: number,
  padT: number,
  padB: number,
): string {
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;
  const spanY = Math.max(1e-6, yMax - yMin);
  return sGrid
    .map((s, i) => {
      const x = padL + (s / Math.max(1, maxS)) * plotW;
      const y = padT + (1 - (values[i] - yMin) / spanY) * plotH;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
}

export function SpatialTelemetryCharts({
  aligned,
  segments,
  hoveredS,
  onHoverS,
  selectedSegmentId,
  onSelectSegment,
}: SpatialTelemetryChartsProps) {
  const w = 720;
  const h = 112;
  const padL = 46;
  const padR = 12;
  const padT = 12;
  const padB = 18;
  const plotW = w - padL - padR;
  const maxS = aligned.s_grid_m[aligned.s_grid_m.length - 1] ?? 1;

  const hoverIdx = findNearestGridIndex(aligned.s_grid_m, hoveredS);
  const cursorX =
    hoveredS !== null ? padL + (hoveredS / Math.max(1, maxS)) * plotW : null;

  const ranges = useMemo(() => {
    const dMin = Math.min(0, ...aligned.cum_delta_ms);
    const dMax = Math.max(50, ...aligned.cum_delta_ms);
    const sMin = Math.min(...aligned.player_speed_kmh, ...aligned.ref_speed_kmh) - 10;
    const sMax = Math.max(...aligned.player_speed_kmh, ...aligned.ref_speed_kmh) + 10;
    const lMin = Math.min(-2, ...aligned.lateral_offset_vs_line_m);
    const lMax = Math.max(2, ...aligned.lateral_offset_vs_line_m);
    return { dMin, dMax, sMin: Math.max(0, sMin), sMax, lMin, lMax };
  }, [aligned]);

  const handleMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    if (rect.width <= 0) return;
    const svgX = ((e.clientX - rect.left) / rect.width) * w;
    const ratio = Math.min(1, Math.max(0, (svgX - padL) / plotW));
    onHoverS(ratio * maxS);
  };

  const renderSegmentsBackdrop = () =>
    segments.map((seg, i) => {
      const x0 = padL + (seg.s_start_m / Math.max(1, maxS)) * plotW;
      const x1 = padL + (seg.s_end_m / Math.max(1, maxS)) * plotW;
      const isSelected = selectedSegmentId === seg.segment_id;
      return (
        <g
          key={seg.segment_id}
          onClick={() => onSelectSegment(seg.segment_id)}
          className="cursor-pointer"
        >
          <rect
            x={x0}
            y={padT}
            width={Math.max(1, x1 - x0)}
            height={h - padT - padB}
            fill={isSelected ? "#0ea5e9" : i % 2 === 0 ? "#1e293b" : "#0f172a"}
            fillOpacity={isSelected ? 0.18 : 0.32}
          />
          <line x1={x0} y1={padT} x2={x0} y2={h - padB} stroke="#1e293b" strokeWidth={1} />
          <text x={x0 + 4} y={h - 4} fill="#64748b" fontSize="9">
            {seg.segment_id.replace(/^seg_/, "S")}
          </text>
        </g>
      );
    });

  const deltaZeroY =
    padT +
    (1 - (0 - ranges.dMin) / Math.max(1e-6, ranges.dMax - ranges.dMin)) * (h - padT - padB);

  return (
    <div className="rounded border border-slate-800 bg-[#111822] p-3">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <h3 className="text-sm font-semibold text-slate-100">
            Synchronized Spatial Telemetry
          </h3>
          {!aligned.completed_track && (
            <span className="rounded bg-rose-950 px-2 py-0.5 text-[11px] font-medium text-rose-200">
              DNF ({(aligned.coverage_ratio * 100).toFixed(0)}% covered)
            </span>
          )}
        </div>
        <div className="font-mono text-xs tabular-nums text-slate-300">
          {hoverIdx !== null ? (
            <>
              s={aligned.s_grid_m[hoverIdx].toFixed(0)}m • Δt=
              {aligned.cum_delta_ms[hoverIdx].toFixed(0)}ms • Δv=
              {aligned.speed_delta_kmh[hoverIdx].toFixed(1)} km/h (
              {aligned.player_speed_kmh[hoverIdx].toFixed(1)} vs{" "}
              {aligned.ref_speed_kmh[hoverIdx].toFixed(1)}) • lat=
              {aligned.lateral_offset_vs_line_m[hoverIdx].toFixed(2)}m • thr=
              {(aligned.throttle[hoverIdx] * 100).toFixed(0)}% • brk=
              {(aligned.brake[hoverIdx] * 100).toFixed(0)}%
            </>
          ) : (
            <span>Hover plots or map to scrub spatial progress (s)</span>
          )}
        </div>
      </div>

      <div className="space-y-2">
        {/* 1. Cumulative time delta */}
        <div>
          <div className="mb-0.5 flex justify-between text-[11px] text-slate-400">
            <span>Cumulative Time Delta vs {aligned.matched_line_id} (ms)</span>
            <span className="font-mono tabular-nums text-amber-300">
              Final: {aligned.cum_delta_ms[aligned.cum_delta_ms.length - 1]?.toFixed(0) ?? 0} ms
            </span>
          </div>
          <svg
            viewBox={`0 0 ${w} ${h}`}
            onPointerMove={handleMove}
            onPointerLeave={() => onHoverS(null)}
            className="h-28 w-full cursor-crosshair rounded bg-[#0b1017]"
          >
            {renderSegmentsBackdrop()}
            <line
              x1={padL}
              y1={deltaZeroY}
              x2={w - padR}
              y2={deltaZeroY}
              stroke="#475569"
              strokeDasharray="3 3"
            />
            <text x={4} y={padT + 10} fill="#94a3b8" fontSize="9">
              {ranges.dMax.toFixed(0)}
            </text>
            <text x={4} y={h - padB} fill="#94a3b8" fontSize="9">
              {ranges.dMin.toFixed(0)}
            </text>
            <polyline
              points={buildPolyline(
                aligned.s_grid_m,
                aligned.cum_delta_ms,
                maxS,
                ranges.dMin,
                ranges.dMax,
                w,
                h,
                padL,
                padR,
                padT,
                padB,
              )}
              fill="none"
              stroke="#fb7185"
              strokeWidth={2}
            />
            {cursorX !== null && (
              <line x1={cursorX} y1={padT} x2={cursorX} y2={h - padB} stroke="#f8fafc" strokeWidth={1} />
            )}
          </svg>
        </div>

        {/* 2. Speed comparison */}
        <div>
          <div className="mb-0.5 flex justify-between text-[11px] text-slate-400">
            <span>Speed Trace (km/h): Player (blue) vs {aligned.matched_line_id} (amber dashed)</span>
          </div>
          <svg
            viewBox={`0 0 ${w} ${h}`}
            onPointerMove={handleMove}
            onPointerLeave={() => onHoverS(null)}
            className="h-28 w-full cursor-crosshair rounded bg-[#0b1017]"
          >
            {renderSegmentsBackdrop()}
            <text x={4} y={padT + 10} fill="#94a3b8" fontSize="9">
              {ranges.sMax.toFixed(0)}
            </text>
            <text x={4} y={h - padB} fill="#94a3b8" fontSize="9">
              {ranges.sMin.toFixed(0)}
            </text>
            <polyline
              points={buildPolyline(
                aligned.s_grid_m,
                aligned.ref_speed_kmh,
                maxS,
                ranges.sMin,
                ranges.sMax,
                w,
                h,
                padL,
                padR,
                padT,
                padB,
              )}
              fill="none"
              stroke="#f59e0b"
              strokeDasharray="5 3"
              strokeWidth={1.6}
            />
            <polyline
              points={buildPolyline(
                aligned.s_grid_m,
                aligned.player_speed_kmh,
                maxS,
                ranges.sMin,
                ranges.sMax,
                w,
                h,
                padL,
                padR,
                padT,
                padB,
              )}
              fill="none"
              stroke="#38bdf8"
              strokeWidth={2}
            />
            {cursorX !== null && (
              <line x1={cursorX} y1={padT} x2={cursorX} y2={h - padB} stroke="#f8fafc" strokeWidth={1} />
            )}
          </svg>
        </div>

        {/* 3. Inputs & lateral offset */}
        <div>
          <div className="mb-0.5 flex justify-between text-[11px] text-slate-400">
            <span>Throttle (green) / Brake (rose) &amp; Line Offset (purple, m)</span>
          </div>
          <svg
            viewBox={`0 0 ${w} ${h}`}
            onPointerMove={handleMove}
            onPointerLeave={() => onHoverS(null)}
            className="h-24 w-full cursor-crosshair rounded bg-[#0b1017]"
          >
            {renderSegmentsBackdrop()}
            <polyline
              points={buildPolyline(
                aligned.s_grid_m,
                aligned.throttle,
                maxS,
                0,
                1.05,
                w,
                h,
                padL,
                padR,
                padT,
                padB,
              )}
              fill="none"
              stroke="#22c55e"
              strokeWidth={1.6}
            />
            <polyline
              points={buildPolyline(
                aligned.s_grid_m,
                aligned.brake,
                maxS,
                0,
                1.05,
                w,
                h,
                padL,
                padR,
                padT,
                padB,
              )}
              fill="none"
              stroke="#f43f5e"
              strokeWidth={1.8}
            />
            <polyline
              points={buildPolyline(
                aligned.s_grid_m,
                aligned.lateral_offset_vs_line_m,
                maxS,
                ranges.lMin,
                ranges.lMax,
                w,
                h,
                padL,
                padR,
                padT,
                padB,
              )}
              fill="none"
              stroke="#c084fc"
              strokeWidth={1.4}
              opacity={0.85}
            />
            {cursorX !== null && (
              <line x1={cursorX} y1={padT} x2={cursorX} y2={h - padB} stroke="#f8fafc" strokeWidth={1} />
            )}
          </svg>
        </div>
      </div>
    </div>
  );
}
