import { referenceLabel } from "./displayLabels";
import { useEffect, useMemo, useRef, useState } from "react";
import type { AlignedSeriesDTO, TrackSegment } from "../types/vektor";
import { findNearestGridIndex } from "../hooks/useSyncedProgress";
import { segmentLabel } from "./segmentLabel";
import "./comparison.css";

interface SpatialTelemetryChartsProps {
  aligned: AlignedSeriesDTO;
  segments: TrackSegment[];
  hoveredS: number | null;
  onHoverS: (s: number | null) => void;
  selectedSegmentId: string | null;
  onSelectSegment: (id: string) => void;
}

type PlotMode = "all" | "delta" | "speed" | "inputs";
interface Series {
  label: string;
  endLabel?: string;
  values: number[];
  stroke: string;
  dash?: string;
}

interface TraceProps extends Omit<SpatialTelemetryChartsProps, "aligned"> {
  grid: number[];
  width: number;
  compact: boolean;
  title: string;
  unit: string;
  lines: Series[];
  min: number;
  max: number;
}

const playerInk = "var(--accent)";
const referenceInk = "var(--text-muted)";

function signed(value: number, precision = 0) {
  return new Intl.NumberFormat(undefined, {
    signDisplay: "exceptZero", minimumFractionDigits: precision, maximumFractionDigits: precision,
  }).format(value);
}

function extent(series: number[], seed: number, compare: (a: number, b: number) => number) {
  return series.reduce((bound, value) => Number.isFinite(value) ? compare(bound, value) : bound, seed);
}

function Trace({ width, compact, grid, title, unit, lines, min, max, segments, selectedSegmentId, onSelectSegment, hoveredS, onHoverS }: TraceProps) {
  const left = 40;
  const hasEndLabels = lines.some((line) => line.endLabel);
  const right = width - (hasEndLabels ? 52 : 12);
  const top = 22;
  const bottom = compact ? 112 : 181;
  const height = bottom + 28;
  const length = Math.max(1, grid.at(-1) ?? 0);
  const x = (s: number) => left + (s / length) * (right - left);
  const y = (v: number) => bottom - ((v - min) / Math.max(0.01, max - min)) * (bottom - top);
  const distanceAt = (event: React.MouseEvent<SVGSVGElement>) => {
    const bounds = event.currentTarget.getBoundingClientRect();
    if (!bounds.width) return null;
    const px = (event.clientX - bounds.left) * width / bounds.width;
    if (px < left || px > right) return null;
    return (px - left) / (right - left) * length;
  };
  const selected = segments.find((segment) => segment.segment_id === selectedSegmentId);
  const selectedStart = selected ? Math.max(0, selected.s_start_m) : 0;
  const selectedEnd = selected ? Math.min(length, selected.s_end_m) : 0;
  const selectedX = selected && selectedStart < selectedEnd ? x((selectedStart + selectedEnd) / 2) : null;
  const ticks = [max, min];
  if (min < 0 && max > 0 && y(0) - top >= 15 && bottom - y(0) >= 15) ticks.splice(1, 0, 0);
  const xTicks = width > 340 ? [0, 0.25, 0.5, 0.75, 1] : [0, 0.5, 1];
  const hoverIdx = findNearestGridIndex(grid, hoveredS);
  const selectedName = selected ? segmentLabel(selected.segment_id) : "";
  const traces = useMemo(() => {
    const plotY = (v: number) => bottom - ((v - min) / Math.max(0.01, max - min)) * (bottom - top);
    return lines.map((line) => ({
      ...line,
      points: line.values.slice(0, grid.length).map((v, i) => {
        const plotX = left + grid[i] / length * (right - left);
        return `${plotX.toFixed(1)},${plotY(v).toFixed(1)}`;
      }).join(" "),
    }));
  }, [lines, grid, min, max, length, right, bottom]);
  const ends = lines.flatMap((line) => {
    const value = line.values[grid.length - 1];
    return line.endLabel && Number.isFinite(value) ? [{ line, endY: y(value), labelY: y(value) }] : [];
  }).sort((a, b) => a.endY - b.endY);
  if (ends.length === 2 && ends[1].endY - ends[0].endY < 14) {
    ends[0].labelY = Math.max(top, Math.min(bottom - 14, (ends[0].endY + ends[1].endY) / 2 - 7));
    ends[1].labelY = ends[0].labelY + 14;
  }
  return (
    <figure className="trace-figure">
      <figcaption><strong>{title}</strong><span>{unit}</span></figcaption>
      <svg role="img" aria-label={title} width="100%" viewBox={`0 0 ${width} ${height}`}
        onPointerMove={(e) => onHoverS(distanceAt(e))} onPointerLeave={() => onHoverS(null)}
        onClick={(e) => {
          const s = distanceAt(e);
          if (s === null) return;
          const segment = segments.find((item) => s >= item.s_start_m && s <= item.s_end_m);
          if (segment) onSelectSegment(segment.segment_id);
        }}>
        {selected && selectedX !== null && (
          <g>
            <rect x={x(selectedStart)} y={top} width={x(selectedEnd) - x(selectedStart)}
              height={bottom - top} fill="var(--accent-tint)" />
            <line x1={selectedX} x2={selectedX} y1={top - 4} y2={bottom} stroke={playerInk} strokeDasharray="2 3" />
            <text x={Math.max(left, Math.min(selectedX, right))} y={12}
              textAnchor={selectedX < left + 64 ? "start" : selectedX > right - 64 ? "end" : "middle"}
              className="selected-trace-label">{selectedName.length > 24 ? selectedName.slice(0, 21) + "…" : selectedName}</text>
          </g>
        )}
        {ticks.map((tick) => (
          <g key={tick} className="trace-axis">
            <line x1={left} x2={right} y1={y(tick)} y2={y(tick)} strokeDasharray={tick === 0 ? undefined : "2 4"} />
            <text textAnchor="end" x={left - 6} y={y(tick) + 4}>{Number(tick.toFixed(1))}</text>
          </g>
        ))}
        {xTicks.map((fraction) => (
          <g className="trace-axis" key={fraction}>
            <line x1={x(length * fraction)} x2={x(length * fraction)} y1={bottom} y2={bottom + 4} />
            <text x={x(length * fraction)} y={bottom + 20} textAnchor={fraction === 1 ? "end" : "middle"}>
              {Math.round(length * fraction)}{fraction === 1 ? " m" : ""}
            </text>
          </g>
        ))}
        {traces.map((line) => (
          <polyline key={line.label} fill="none" stroke={line.stroke} strokeWidth={2}
            strokeLinejoin="round" strokeDasharray={line.dash} points={line.points} />
        ))}
        {ends.map(({ line, endY, labelY }) => (
          <g key={line.label}>
            <line x1={right} x2={right + 5} y1={endY} y2={labelY} stroke={line.stroke} />
            <text x={right + 8} y={labelY + 4} fill={line.stroke} fontSize="11" fontWeight="600">{line.endLabel}</text>
          </g>
        ))}
        {hoverIdx !== null && (
          <g pointerEvents="none">
            <line x1={x(grid[hoverIdx])} x2={x(grid[hoverIdx])} y1={top} y2={bottom} stroke="var(--text-primary)" />
            {lines.filter((line) => line.values[hoverIdx] !== undefined).map((line) => (
              <circle key={line.label} cx={x(grid[hoverIdx])} cy={y(line.values[hoverIdx])} r="3.5"
                fill={line.stroke} stroke="white" strokeWidth="1.5" />
            ))}
          </g>
        )}
      </svg>
      {lines.length > 1 && (
        <ul className="trace-key" aria-label={`${title} lines`}>{lines.map((line) =>
          <li key={line.label}><i style={{borderColor: line.stroke, borderTopStyle: line.dash ? "dashed" : "solid"}} />{line.label}</li>
        )}</ul>
      )}
    </figure>
  );
}

export function SpatialTelemetryCharts({ aligned, ...interaction }: SpatialTelemetryChartsProps) {
  const [plotMode, setPlotMode] = useState<PlotMode>("delta");
  const trackRef = useRef<HTMLDivElement>(null);
  const [plotWidth, setPlotWidth] = useState(600);
  useEffect(() => {
    const node = trackRef.current;
    if (!node || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry.contentRect.width > 0) setPlotWidth(Math.max(140, Math.round(entry.contentRect.width)));
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  const finalDelta = aligned.cum_delta_ms.at(-1);
  const currentIdx = findNearestGridIndex(aligned.s_grid_m, interaction.hoveredS);
  const common = { ...interaction, width: plotWidth, grid: aligned.s_grid_m, compact: plotMode === "all" };
  const maxDelta = extent(aligned.cum_delta_ms, 0, Math.max);
  const minDelta = extent(aligned.cum_delta_ms, 0, Math.min);
  const maxSpeed = extent(aligned.ref_speed_kmh, extent(aligned.player_speed_kmh, 0, Math.max), Math.max);
  const peak = extent(aligned.player_speed_kmh, 0, Math.max);
  const maxSpeedDelta = extent(aligned.speed_delta_kmh, -Infinity, Math.max);
  const minSpeedDelta = extent(aligned.speed_delta_kmh, Infinity, Math.min);
  const sample = (values: number[], precision: number) => currentIdx !== null ? values[currentIdx]?.toFixed(precision) ?? "—" : "—";
  return (
    <section aria-label="Synchronized Spatial Telemetry" className="trace-pane">
      <div className="comparison-pane-header">
        <h2>Telemetry</h2>
        <div role="group" aria-label="Telemetry chart view mode" className="trace-modes">
          {(["delta", "speed", "inputs", "all"] as const).map((mode) =>
            <button key={mode} type="button" aria-pressed={plotMode === mode} onClick={() => setPlotMode(mode)}>
              {mode === "delta" ? "Delta" : mode === "speed" ? "Speed" : mode === "inputs" ? "Inputs" : "All"}
            </button>)}
        </div>
      </div>
      <div className="trace-summary">
        <strong>{finalDelta === undefined ? "—" : `${signed(finalDelta)} ms`}</strong>
        <span>{!aligned.completed_track ? "at end of capture" : "at finish"} vs {referenceLabel(aligned.matched_line_id)}</span>
      </div>
      <div ref={trackRef} className="trace-plots">
        {(plotMode === "all" || plotMode === "delta") && (
          <Trace {...common} title="Cumulative time delta" unit="ms" min={minDelta} max={Math.max(maxDelta, minDelta === 0 ? 1 : 0)}
            lines={[{ label: "Time delta", values: aligned.cum_delta_ms, stroke: playerInk }]} />
        )}
        {(plotMode === "all" || plotMode === "speed") && (
          <Trace {...common} title="Speed" unit="km/h" min={0} max={Math.max(1, Math.ceil(maxSpeed / 10) * 10)}
            lines={[{label: "Reference · " + aligned.matched_line_id, values: aligned.ref_speed_kmh, stroke: referenceInk, dash: "6 4"},
              {label: "This lap", values: aligned.player_speed_kmh, stroke: playerInk}]} />
        )}
        {(plotMode === "all" || plotMode === "inputs") && <>
          <Trace {...common} title="Pedal inputs" unit="%" min={0} max={100}
            lines={[{label: "Throttle", values: aligned.throttle.map((v) => v * 100), stroke: playerInk},
              {label: "Brake", values: aligned.brake.map((v) => v * 100), stroke: referenceInk, dash: "6 4"}]} />
          <Trace {...common} title="Lateral offset from reference" unit="m"
            min={Math.floor(extent(aligned.lateral_offset_vs_line_m, -1, Math.min))}
            max={Math.ceil(extent(aligned.lateral_offset_vs_line_m, 1, Math.max))}
            lines={[{label: "Lateral offset", values: aligned.lateral_offset_vs_line_m, stroke: playerInk}]} />
        </>}
      </div>
      <div className="trace-scrubber">
        <label>Inspect distance
          <input type="range" aria-label="Scrub spatial distance along track (meters)"
            min={0} max={aligned.s_grid_m.at(-1) ?? 0} step={1} value={interaction.hoveredS ?? 0}
            onChange={(event) => interaction.onHoverS(Number(event.target.value))} />
        </label>
        <span>{currentIdx === null ? "—" : sample(aligned.s_grid_m, 0) + " m"}</span>
        {currentIdx !== null && <button type="button" onClick={() => interaction.onHoverS(null)}>Reset</button>}
      </div>
      {currentIdx !== null && (
        <p className="trace-readout">
          <span>Delta <b>{sample(aligned.cum_delta_ms, 0)} ms</b></span>
          <span>Speed <b>{sample(aligned.player_speed_kmh, 1)} / {sample(aligned.ref_speed_kmh, 1)} km/h</b></span>
          <span>Speed delta <b>{sample(aligned.speed_delta_kmh, 1)} km/h</b></span>
          <span>Offset <b>{sample(aligned.lateral_offset_vs_line_m, 2)} m</b></span>
          <span>Throttle <b>{Math.round((aligned.throttle[currentIdx] ?? 0) * 100)}%</b></span>
          <span>Brake <b>{Math.round((aligned.brake[currentIdx] ?? 0) * 100)}%</b></span>
        </p>
      )}
      <details className="trace-details">
        <summary>Alignment and speed details</summary>
        <dl>
          <div><dt>Peak speed</dt><dd>{peak.toFixed(1)} km/h</dd></div>
          <div><dt>Speed delta range</dt><dd>{Number.isFinite(minSpeedDelta) ? `${signed(minSpeedDelta, 1)} to ${signed(maxSpeedDelta, 1)} km/h` : "—"}</dd></div>
          <div><dt>Alignment RMS error</dt><dd>{aligned.alignment_rms_error_m.toFixed(2)} m</dd></div>
        </dl>
      </details>
    </section>
  );
}
