import { useId, useMemo, useState } from "react";
import { ArrowDownRight, ArrowUpRight } from "lucide-react";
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

type PlotMode = "all" | "delta" | "speed" | "inputs";

function toCoords(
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
): { x: number; y: number }[] {
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;
  const spanY = Math.max(1e-6, yMax - yMin);
  return sGrid.map((s, i) => ({
    x: padL + (s / Math.max(1, maxS)) * plotW,
    y: padT + (1 - ((values[i] ?? 0) - yMin) / spanY) * plotH,
  }));
}

function coordsToPolyline(coords: { x: number; y: number }[]): string {
  return coords.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
}

function coordsToArea(coords: { x: number; y: number }[], baselineY: number): string {
  if (coords.length === 0) return "";
  const firstX = coords[0].x.toFixed(1);
  const lastX = coords[coords.length - 1].x.toFixed(1);
  const base = baselineY.toFixed(1);
  return `${firstX},${base} ${coordsToPolyline(coords)} ${lastX},${base}`;
}

export function SpatialTelemetryCharts({
  aligned,
  segments,
  hoveredS,
  onHoverS,
  selectedSegmentId,
  onSelectSegment,
}: SpatialTelemetryChartsProps) {
  const [plotMode, setPlotMode] = useState<PlotMode>("all");
  const deltaGradId = useId();
  const speedGradId = useId();
  const scrubberId = useId();

  const w = 720;
  const h = plotMode === "all" ? 116 : 220;
  const padL = 46;
  const padR = 14;
  const padT = 14;
  const padB = 20;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;
  const maxS = Math.max(1, aligned.s_grid_m[aligned.s_grid_m.length - 1] ?? 1);

  const hoverIdx = findNearestGridIndex(aligned.s_grid_m, hoveredS);
  const cursorX = hoveredS !== null ? padL + (hoveredS / maxS) * plotW : null;

  const ranges = useMemo(() => {
    const cumDelta = aligned.cum_delta_ms.length > 0 ? aligned.cum_delta_ms : [0];
    const pSpeed = aligned.player_speed_kmh.length > 0 ? aligned.player_speed_kmh : [0];
    const rSpeed = aligned.ref_speed_kmh.length > 0 ? aligned.ref_speed_kmh : [0];
    const latOff = aligned.lateral_offset_vs_line_m.length > 0 ? aligned.lateral_offset_vs_line_m : [0];
    const dMin = Math.min(0, ...cumDelta);
    const dMax = Math.max(50, ...cumDelta);
    const sMin = Math.max(0, Math.min(...pSpeed, ...rSpeed) - 10);
    const sMax = Math.max(...pSpeed, ...rSpeed) + 10;
    const lMin = Math.min(-2, ...latOff);
    const lMax = Math.max(2, ...latOff);
    return { dMin, dMax, sMin, sMax, lMin, lMax };
  }, [aligned]);

  const finalDeltaMs = aligned.cum_delta_ms[aligned.cum_delta_ms.length - 1] ?? 0;
  const peakSpeed =
    aligned.player_speed_kmh.length > 0 ? Math.max(...aligned.player_speed_kmh) : 0;
  const minSpeedDelta =
    aligned.speed_delta_kmh.length > 0 ? Math.min(...aligned.speed_delta_kmh) : 0;
  const maxSpeedDelta =
    aligned.speed_delta_kmh.length > 0 ? Math.max(...aligned.speed_delta_kmh) : 0;
  const deltaPositive = finalDeltaMs > 0;

  const handleMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    if (rect.width <= 0) return;
    const svgX = ((e.clientX - rect.left) / rect.width) * w;
    const ratio = Math.min(1, Math.max(0, (svgX - padL) / plotW));
    onHoverS(ratio * maxS);
  };

  const renderSegmentsBackdrop = () =>
    segments.map((seg, i) => {
      const x0 = padL + (seg.s_start_m / maxS) * plotW;
      const x1 = padL + (seg.s_end_m / maxS) * plotW;
      const bandW = x1 - x0;
      const isSelected = selectedSegmentId === seg.segment_id;
      const shortCode =
        seg.segment_id.match(/^(seg_\d+)/i)?.[1]?.replace(/^seg_/i, "S") ?? seg.segment_id;
      const label = bandW >= 135 ? seg.segment_id.replace(/^seg_/, "S") : shortCode;
      return (
        <g
          key={seg.segment_id}
          onClick={() => onSelectSegment(seg.segment_id)}
          className="cursor-pointer"
        >
          <title>{seg.segment_id}</title>
          <rect
            x={x0}
            y={padT}
            width={Math.max(1, bandW)}
            height={plotH}
            fill={isSelected ? "#4B5CE7" : i % 2 === 0 ? "#F4F6FA" : "#FFFFFF"}
            fillOpacity={isSelected ? 0.1 : 0.7}
          />
          <line x1={x0} y1={padT} x2={x0} y2={h - padB} stroke="#E6E8EE" strokeWidth={1} />
          {bandW >= 24 && (
            <text
              x={x0 + 5}
              y={h - 5}
              fill={isSelected ? "#4B5CE7" : "#5C6470"}
              fontSize="9.5"
              fontWeight={isSelected ? "600" : "500"}
            >
              {label}
            </text>
          )}
        </g>
      );
    });

  const deltaZeroY =
    padT +
    (1 - (0 - ranges.dMin) / Math.max(1e-6, ranges.dMax - ranges.dMin)) * plotH;

  const deltaCoords = toCoords(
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
  );
  const playerSpeedCoords = toCoords(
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
  );
  const refSpeedCoords = toCoords(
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
  );
  const throttleCoords = toCoords(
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
  );
  const brakeCoords = toCoords(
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
  );
  const latCoords = toCoords(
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
  );

  const deltaStroke = deltaPositive ? "#E11D48" : "#4B5CE7";
  const wholeDelta = Math.trunc(finalDeltaMs);
  const fracDelta = Math.abs(finalDeltaMs - wholeDelta)
    .toFixed(1)
    .slice(1);

  return (
    <section aria-label="Synchronized Spatial Telemetry" className="rl-card flex h-full flex-col p-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-[13px] font-medium text-[#4B5563]">
              Cumulative Delta vs <span className="font-mono text-[#111827]">{aligned.matched_line_id}</span>
            </h2>
            {!aligned.completed_track && (
              <span className="rounded-full bg-[#FFF1F2] px-2 py-0.5 text-[11px] font-semibold text-[#9F1239]">
                DNF • {(aligned.coverage_ratio * 100).toFixed(0)}% covered
              </span>
            )}
          </div>

          <div className="mt-1 flex flex-wrap items-baseline gap-x-4 gap-y-1">
            <div className="font-mono text-[22px] font-semibold leading-tight tracking-[-0.025em] tabular-nums text-[#111827]">
              {finalDeltaMs >= 0 ? "+" : ""}
              {wholeDelta}
              <span className="text-base font-medium text-[#5C6470]">{fracDelta} ms</span>
            </div>

            <div className="flex flex-wrap items-center gap-2.5 text-xs font-medium tabular-nums">
              <span className="inline-flex items-center gap-0.5 text-[#15803D]">
                <ArrowUpRight strokeWidth={2} className="h-3.5 w-3.5" aria-hidden="true" />
                {peakSpeed.toFixed(1)} km/h peak
                {maxSpeedDelta > 0 ? ` (+${maxSpeedDelta.toFixed(1)})` : ""}
              </span>
              <span className="inline-flex items-center gap-0.5 text-[#BE123C]">
                <ArrowDownRight strokeWidth={2} className="h-3.5 w-3.5" aria-hidden="true" />
                {minSpeedDelta.toFixed(1)} km/h min Δv
              </span>
              <span className="rounded-full bg-[#F4F5F7] px-2 py-0.5 font-mono text-[11px] text-[#4B5563]">
                RMS {aligned.alignment_rms_error_m.toFixed(2)} m
              </span>
            </div>
          </div>
        </div>

        <div
          role="group"
          aria-label="Telemetry chart view mode"
          className="inline-flex shrink-0 self-start rounded-lg border border-[#E6E8EE] bg-[#F4F5F7] p-0.5"
        >
          {(
            [
              ["all", "All"],
              ["delta", "Delta"],
              ["speed", "Speed"],
              ["inputs", "Inputs"],
            ] as [PlotMode, string][]
          ).map(([mode, label]) => (
            <button
              key={mode}
              type="button"
              onClick={() => setPlotMode(mode)}
              aria-pressed={plotMode === mode}
              className={`rl-btn min-h-[28px] rounded-md px-2.5 py-1 text-xs font-medium ${
                plotMode === mode
                  ? "bg-white text-[#111827] ring-1 ring-[#E6E8EE]"
                  : "text-[#4B5563] hover:text-[#111827]"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {/* Synchronized Spatial Readout + Keyboard Scrubber */}
      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg bg-[#F4F5F7] px-3 py-1.5 font-mono text-[11px] tabular-nums text-[#374151]">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5">
          {hoverIdx !== null ? (
            <>
              <span>
                <strong>s</strong>={(aligned.s_grid_m[hoverIdx] ?? 0).toFixed(0)}m
              </span>
              <span>
                <strong>Δt</strong>={(aligned.cum_delta_ms[hoverIdx] ?? 0).toFixed(0)} ms
              </span>
              <span>
                <strong>Δv</strong>={(aligned.speed_delta_kmh[hoverIdx] ?? 0).toFixed(1)} km/h (
                {(aligned.player_speed_kmh[hoverIdx] ?? 0).toFixed(1)} vs{" "}
                {(aligned.ref_speed_kmh[hoverIdx] ?? 0).toFixed(1)})
              </span>
              <span>
                <strong>lat</strong>={(aligned.lateral_offset_vs_line_m[hoverIdx] ?? 0).toFixed(2)} m
              </span>
              <span>
                <strong>thr</strong>={((aligned.throttle[hoverIdx] ?? 0) * 100).toFixed(0)}%
              </span>
              <span>
                <strong>brk</strong>={((aligned.brake[hoverIdx] ?? 0) * 100).toFixed(0)}%
              </span>
            </>
          ) : (
            <span className="font-sans text-[#4B5563]">
              Hover plots or use scrubber to inspect synchronized progress
            </span>
          )}
        </div>

        <div className="flex items-center gap-2">
          <label htmlFor={scrubberId} className="sr-only">
            Scrub spatial distance along track (meters)
          </label>
          <input
            id={scrubberId}
            type="range"
            min={0}
            max={Math.round(maxS)}
            step={1}
            value={Math.round(hoveredS ?? 0)}
            onChange={(e) => onHoverS(Number(e.target.value))}
            className="h-1.5 w-24 cursor-pointer accent-[#4B5CE7]"
          />
          {hoveredS !== null && (
            <button
              type="button"
              onClick={() => onHoverS(null)}
              className="font-sans text-[11px] font-medium text-[#4B5CE7] hover:underline"
            >
              Reset
            </button>
          )}
        </div>
      </div>

      <div className="mt-3 space-y-2.5">
        {(plotMode === "all" || plotMode === "delta") && (
          <div>
            <div className="mb-1 flex items-center justify-between text-[11px] font-medium text-[#4B5563]">
              <span>Cumulative Time Delta (ms)</span>
              <span className="font-mono tabular-nums text-[#111827]">
                Final {finalDeltaMs.toFixed(0)} ms
              </span>
            </div>
            <svg
              viewBox={`0 0 ${w} ${h}`}
              onPointerMove={handleMove}
              onPointerLeave={() => onHoverS(null)}
              className={`${
                plotMode === "all" ? "h-28" : "h-52"
              } w-full cursor-crosshair rounded-[10px] border border-[#E6E8EE] bg-white`}
            >
              <defs>
                <linearGradient id={deltaGradId} x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor={deltaStroke} stopOpacity="0.16" />
                  <stop offset="100%" stopColor={deltaStroke} stopOpacity="0.0" />
                </linearGradient>
              </defs>
              {renderSegmentsBackdrop()}
              <line
                x1={padL}
                y1={deltaZeroY}
                x2={w - padR}
                y2={deltaZeroY}
                stroke="#CBD5E1"
                strokeDasharray="3 3"
              />
              <text x={padL - 7} y={padT + 9} textAnchor="end" fill="#5C6470" fontSize="9.5">
                {ranges.dMax.toFixed(0)}
              </text>
              <text x={padL - 7} y={h - padB} textAnchor="end" fill="#5C6470" fontSize="9.5">
                {ranges.dMin.toFixed(0)}
              </text>
              <polygon points={coordsToArea(deltaCoords, deltaZeroY)} fill={`url(#${deltaGradId})`} />
              <polyline
                points={coordsToPolyline(deltaCoords)}
                fill="none"
                stroke={deltaStroke}
                strokeWidth={2}
                strokeLinejoin="round"
              />
              {cursorX !== null && hoverIdx !== null && deltaCoords[hoverIdx] && (
                <g pointerEvents="none">
                  <line x1={cursorX} y1={padT} x2={cursorX} y2={h - padB} stroke="#111827" strokeWidth={1} />
                  <circle
                    cx={deltaCoords[hoverIdx].x}
                    cy={deltaCoords[hoverIdx].y}
                    r={3.5}
                    fill={deltaStroke}
                    stroke="#FFFFFF"
                    strokeWidth={1.5}
                  />
                </g>
              )}
            </svg>
          </div>
        )}

        {(plotMode === "all" || plotMode === "speed") && (
          <div>
            <div className="mb-1 flex flex-wrap items-center justify-between gap-2 text-[11px] font-medium text-[#4B5563]">
              <span>Speed Trace (km/h)</span>
              <span className="flex items-center gap-3">
                <span className="inline-flex items-center gap-1">
                  <span className="h-0.5 w-3 bg-[#4B5CE7]" /> Player
                </span>
                <span className="inline-flex items-center gap-1">
                  <span className="h-0.5 w-3 border-t-2 border-dashed border-[#D97706]" />{" "}
                  {aligned.matched_line_id}
                </span>
              </span>
            </div>
            <svg
              viewBox={`0 0 ${w} ${h}`}
              onPointerMove={handleMove}
              onPointerLeave={() => onHoverS(null)}
              className={`${
                plotMode === "all" ? "h-28" : "h-52"
              } w-full cursor-crosshair rounded-[10px] border border-[#E6E8EE] bg-white`}
            >
              <defs>
                <linearGradient id={speedGradId} x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="#4B5CE7" stopOpacity="0.14" />
                  <stop offset="100%" stopColor="#4B5CE7" stopOpacity="0.0" />
                </linearGradient>
              </defs>
              {renderSegmentsBackdrop()}
              <line
                x1={padL}
                y1={padT + plotH / 2}
                x2={w - padR}
                y2={padT + plotH / 2}
                stroke="#EAECEF"
                strokeDasharray="3 3"
              />
              <text x={padL - 7} y={padT + 9} textAnchor="end" fill="#5C6470" fontSize="9.5">
                {ranges.sMax.toFixed(0)}
              </text>
              <text x={padL - 7} y={h - padB} textAnchor="end" fill="#5C6470" fontSize="9.5">
                {ranges.sMin.toFixed(0)}
              </text>
              <polygon
                points={coordsToArea(playerSpeedCoords, h - padB)}
                fill={`url(#${speedGradId})`}
              />
              <polyline
                points={coordsToPolyline(refSpeedCoords)}
                fill="none"
                stroke="#D97706"
                strokeDasharray="5 3"
                strokeWidth={1.6}
              />
              <polyline
                points={coordsToPolyline(playerSpeedCoords)}
                fill="none"
                stroke="#4B5CE7"
                strokeWidth={2}
                strokeLinejoin="round"
              />
              {cursorX !== null && hoverIdx !== null && playerSpeedCoords[hoverIdx] && (
                <g pointerEvents="none">
                  <line x1={cursorX} y1={padT} x2={cursorX} y2={h - padB} stroke="#111827" strokeWidth={1} />
                  <circle
                    cx={playerSpeedCoords[hoverIdx].x}
                    cy={playerSpeedCoords[hoverIdx].y}
                    r={3.5}
                    fill="#4B5CE7"
                    stroke="#FFFFFF"
                    strokeWidth={1.5}
                  />
                </g>
              )}
            </svg>
          </div>
        )}

        {(plotMode === "all" || plotMode === "inputs") && (
          <div>
            <div className="mb-1 flex flex-wrap items-center justify-between gap-2 text-[11px] font-medium text-[#4B5563]">
              <span>Inputs &amp; Line Offset (m)</span>
              <span className="flex items-center gap-3">
                <span className="inline-flex items-center gap-1">
                  <span className="h-0.5 w-3 bg-[#16A34A]" /> Throttle
                </span>
                <span className="inline-flex items-center gap-1">
                  <span className="h-0.5 w-3 bg-[#E11D48]" /> Brake
                </span>
                <span className="inline-flex items-center gap-1">
                  <span className="h-0.5 w-3 bg-[#0284C7]" /> Lat offset
                </span>
              </span>
            </div>
            <svg
              viewBox={`0 0 ${w} ${h}`}
              onPointerMove={handleMove}
              onPointerLeave={() => onHoverS(null)}
              className={`${
                plotMode === "all" ? "h-24" : "h-52"
              } w-full cursor-crosshair rounded-[10px] border border-[#E6E8EE] bg-white`}
            >
              {renderSegmentsBackdrop()}
              <polyline
                points={coordsToPolyline(throttleCoords)}
                fill="none"
                stroke="#16A34A"
                strokeWidth={1.65}
              />
              <polyline
                points={coordsToPolyline(brakeCoords)}
                fill="none"
                stroke="#E11D48"
                strokeWidth={1.75}
              />
              <polyline
                points={coordsToPolyline(latCoords)}
                fill="none"
                stroke="#0284C7"
                strokeWidth={1.4}
                opacity={0.85}
              />
              {cursorX !== null && (
                <line x1={cursorX} y1={padT} x2={cursorX} y2={h - padB} stroke="#111827" strokeWidth={1} />
              )}
            </svg>
          </div>
        )}
      </div>
    </section>
  );
}
