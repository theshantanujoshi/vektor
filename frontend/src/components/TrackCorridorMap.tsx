import { useId, useMemo } from "react";
import type {
  AlignedSeriesDTO,
  PerformanceAttribution,
  TrackCorridorDTO,
} from "../types/vektor";
import { findNearestGridIndex } from "../hooks/useSyncedProgress";

interface TrackCorridorMapProps {
  track: TrackCorridorDTO;
  aligned: AlignedSeriesDTO | null;
  attributions: PerformanceAttribution[];
  hoveredS: number | null;
  onHoverS: (s: number | null) => void;
  selectedSegmentId: string | null;
  onSelectSegment: (id: string) => void;
}

const SURFACE_COLORS: Record<string, string> = {
  asphalt: "#64748b",
  dirt: "#b45309",
  grass: "#15803d",
  ice: "#0369a1",
  plastic: "#be185d",
};

const LINE_COLORS = ["#b45309", "#0f766e", "#0369a1"];

export function TrackCorridorMap({
  track,
  aligned,
  attributions,
  hoveredS,
  onHoverS,
  selectedSegmentId,
  onSelectSegment,
}: TrackCorridorMapProps) {
  const gridPatternId = useId();
  const width = 540;
  const height = 340;
  const pad = 20;

  const projection = useMemo(() => {
    const allPts: [number, number][] = [
      ...track.left_boundary_xz,
      ...track.right_boundary_xz,
      ...(aligned?.player_xz ?? []),
    ];
    let minX = Infinity;
    let maxX = -Infinity;
    let minZ = Infinity;
    let maxZ = -Infinity;
    for (const [x, z] of allPts) {
      if (x < minX) minX = x;
      if (x > maxX) maxX = x;
      if (z < minZ) minZ = z;
      if (z > maxZ) maxZ = z;
    }
    const spanX = Math.max(10, maxX - minX);
    const spanZ = Math.max(10, maxZ - minZ);
    const scale = Math.min((width - pad * 2) / spanX, (height - pad * 2) / spanZ);
    const offsetX = (width - spanX * scale) / 2 - minX * scale;
    const offsetY = (height - spanZ * scale) / 2 - minZ * scale;
    const toSvg = ([x, z]: [number, number]): [number, number] => [
      x * scale + offsetX,
      height - (z * scale + offsetY),
    ];
    return { toSvg };
  }, [track, aligned]);

  const toPointsAttr = (pts: [number, number][]) =>
    pts
      .map((p) => {
        const [sx, sy] = projection.toSvg(p);
        return `${sx.toFixed(1)},${sy.toFixed(1)}`;
      })
      .join(" ");

  const corridorPolygon = useMemo(() => {
    const left = track.left_boundary_xz.map((p) => projection.toSvg(p));
    const right = [...track.right_boundary_xz].reverse().map((p) => projection.toSvg(p));
    return [...left, ...right].map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  }, [track, projection]);

  const hoverIdx = findNearestGridIndex(track.s_grid_m, hoveredS);
  const hoverPoint = useMemo(() => {
    if (hoverIdx === null) return null;
    const pt = aligned?.player_xz[hoverIdx] ?? track.centerline_xz[hoverIdx];
    return pt ? projection.toSvg(pt) : null;
  }, [hoverIdx, aligned, track, projection]);

  const divergencePaths = useMemo(() => {
    if (!aligned || aligned.route_divergences.length === 0) return [];
    return aligned.route_divergences.map((div) => {
      const pts = aligned.player_xz.filter((_, i) => {
        const s = aligned.s_grid_m[i];
        return s >= div.s_start_m && s <= div.s_end_m;
      });
      return toPointsAttr(pts);
    });
  }, [aligned, projection]);

  const onsetMarkers = useMemo(() => {
    return attributions
      .filter((a) => a.rank === 1)
      .map((a) => {
        const idx = findNearestGridIndex(track.s_grid_m, a.onset_s_m);
        if (idx === null) return null;
        const pt = aligned?.player_xz[idx] ?? track.centerline_xz[idx];
        const [sx, sy] = projection.toSvg(pt);
        return { id: a.attribution_id, seg: a.segment_id, s: a.onset_s_m, sx, sy };
      })
      .filter((x): x is NonNullable<typeof x> => x !== null);
  }, [attributions, track, aligned, projection]);

  const handleSvgMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    const px = ((e.clientX - rect.left) / rect.width) * width;
    const py = ((e.clientY - rect.top) / rect.height) * height;
    let bestIdx = 0;
    let bestDist = Infinity;
    for (let i = 0; i < track.centerline_xz.length; i += 2) {
      const [sx, sy] = projection.toSvg(track.centerline_xz[i]);
      const d = (sx - px) ** 2 + (sy - py) ** 2;
      if (d < bestDist) {
        bestDist = d;
        bestIdx = i;
      }
    }
    onHoverS(track.s_grid_m[bestIdx] ?? null);
  };

  const startPoint = projection.toSvg(track.centerline_xz[0]);
  const finishPoint = projection.toSvg(track.centerline_xz[track.centerline_xz.length - 1]);
  const preFinishPoint = projection.toSvg(
    track.centerline_xz[Math.max(0, track.centerline_xz.length - 3)],
  );
  const finishAngle =
    (Math.atan2(finishPoint[1] - preFinishPoint[1], finishPoint[0] - preFinishPoint[0]) * 180) /
    Math.PI;

  return (
    <section
      aria-label="2D Track Corridor and Valid Racing Lines"
      className="vk-card flex h-full flex-col p-5"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <span className="vk-eyebrow">Track corridor</span>
          <h2 className="vk-card-title mt-1">Valid racing lines</h2>
          <p className="mt-0.5 font-mono text-[10.5px] tabular-nums text-[var(--text-muted)]">
            {track.map_or_seed} · {track.total_length_m.toFixed(0)} m ·{" "}
            {track.valid_lines.length} reference cluster{track.valid_lines.length === 1 ? "" : "s"}
          </p>
        </div>
        <span className="vk-chip vk-chip-neutral shrink-0">2D projection</span>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-[10px] font-medium text-[var(--text-muted)]">
        <span className="inline-flex items-center gap-1.5">
          <span className="h-2.5 w-4 rounded-[2px] border border-[#aeb7c6] bg-[#e7ebf2]" />
          Corridor
        </span>
        {track.valid_lines.map((line, i) => (
          <span key={line.line_id} className="inline-flex items-center gap-1.5 font-mono">
            <span
              className="h-0.5 w-4 rounded-full"
              style={{ backgroundColor: LINE_COLORS[i % LINE_COLORS.length] }}
            />
            {line.line_id}
            {aligned?.matched_line_id === line.line_id ? (
              <span className="font-sans text-[9px] font-semibold uppercase tracking-[0.05em] text-[var(--accent)]">
                matched
              </span>
            ) : null}
          </span>
        ))}
        {aligned && (
          <span className="inline-flex items-center gap-1.5">
            <span className="h-0.5 w-4 rounded-full bg-[var(--accent)]" />
            Player
          </span>
        )}
        {onsetMarkers.length > 0 && (
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full border border-white bg-[var(--warning)]" />
            Onset
          </span>
        )}
      </div>

      <div className="mt-3 overflow-hidden rounded-[var(--radius-control)] border border-[var(--border-subtle)] bg-[var(--bg-well)]">
        <svg
          viewBox={`0 0 ${width} ${height}`}
          role="img"
          aria-label="2D Track corridor and racing lines map"
          onPointerMove={handleSvgMove}
          onPointerLeave={() => onHoverS(null)}
          className="h-64 w-full cursor-crosshair select-none xl:h-[300px]"
        >
          <defs>
            <pattern id={gridPatternId} width="18" height="18" patternUnits="userSpaceOnUse">
              <circle cx="1.5" cy="1.5" r="0.85" fill="#d7dce5" />
            </pattern>
          </defs>

          <rect width={width} height={height} fill={`url(#${gridPatternId})`} />

          <polygon
            points={corridorPolygon}
            fill="#e7ebf2"
            stroke="#aeb7c6"
            strokeWidth={1.2}
            strokeLinejoin="round"
          />

          {track.segments.map((seg) => {
            const pts = track.centerline_xz.filter((_, i) => {
              const s = track.s_grid_m[i];
              return s >= seg.s_start_m && s <= seg.s_end_m;
            });
            const isSelected = selectedSegmentId === seg.segment_id;
            const color = SURFACE_COLORS[seg.dominant_surface] ?? "#64748b";
            return (
              <polyline
                key={seg.segment_id}
                points={toPointsAttr(pts)}
                fill="none"
                stroke={isSelected ? "var(--text-primary)" : color}
                strokeWidth={isSelected ? 4 : 1.7}
                strokeDasharray={seg.kind === "straight" ? "4 3" : undefined}
                strokeLinecap="round"
                strokeLinejoin="round"
                opacity={isSelected ? 0.95 : 0.48}
                className="cursor-pointer"
                onClick={() => onSelectSegment(seg.segment_id)}
              >
                <title>{`${seg.segment_id} (${seg.kind}, ${seg.dominant_surface})`}</title>
              </polyline>
            );
          })}

          {track.valid_lines.map((line, idx) => (
            <polyline
              key={line.line_id}
              points={toPointsAttr(line.points_xz)}
              fill="none"
              stroke={LINE_COLORS[idx % LINE_COLORS.length]}
              strokeWidth={aligned?.matched_line_id === line.line_id ? 2.2 : 1.3}
              strokeDasharray="6 3"
              strokeLinecap="round"
              strokeLinejoin="round"
              opacity={0.9}
            />
          ))}

          {aligned && (
            <polyline
              points={toPointsAttr(aligned.player_xz)}
              fill="none"
              stroke="var(--accent)"
              strokeWidth={2.4}
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          )}

          {divergencePaths.map((pts, i) => (
            <polyline
              key={i}
              points={pts}
              fill="none"
              stroke="var(--danger)"
              strokeWidth={3.2}
              strokeLinecap="round"
              opacity={0.85}
            />
          ))}

          {onsetMarkers.map((m) => (
            <g key={m.id}>
              <circle
                cx={m.sx}
                cy={m.sy}
                r={5}
                fill="var(--warning)"
                stroke="#FFFFFF"
                strokeWidth={2}
              />
              <title>{`${m.seg} deficit onset at s=${m.s.toFixed(0)}m`}</title>
            </g>
          ))}

          <g pointerEvents="none">
            <circle cx={startPoint[0]} cy={startPoint[1]} r={3.5} fill="#FFFFFF" stroke="var(--text-primary)" strokeWidth={1.5} />
            <text x={startPoint[0] + 7} y={startPoint[1] + 3} fill="var(--text-muted)" fontSize="8" fontWeight="600" letterSpacing="0.06em">
              START
            </text>
            <g transform={`translate(${finishPoint[0]},${finishPoint[1]}) rotate(${finishAngle})`}>
              <path d="M0 0 L-8 -4 L-8 4 Z" fill="var(--text-primary)" />
            </g>
            <text x={finishPoint[0] - 11} y={finishPoint[1] - 8} textAnchor="end" fill="var(--text-muted)" fontSize="8" fontWeight="600" letterSpacing="0.06em">
              FINISH
            </text>
          </g>

          {hoverPoint && (
            <g pointerEvents="none">
              <circle cx={hoverPoint[0]} cy={hoverPoint[1]} r={9} fill="var(--accent)" fillOpacity={0.16} />
              <circle
                cx={hoverPoint[0]}
                cy={hoverPoint[1]}
                r={4.5}
                fill="var(--accent)"
                stroke="#FFFFFF"
                strokeWidth={2}
              />
            </g>
          )}
        </svg>
      </div>

      {aligned && (
        <div className="mt-4 grid grid-cols-3 gap-3 border-t border-[var(--border-subtle)] pt-3">
          <div>
            <div className="vk-stat-label">Coverage</div>
            <div className="vk-stat-value mt-1">
              {(aligned.coverage_ratio * 100).toFixed(0)}%{" "}
              <span className="font-normal text-[var(--text-muted)]">
                ({aligned.covered_s_max_m.toFixed(0)} m)
              </span>
            </div>
            <div className="mt-1.5 h-1 w-full overflow-hidden rounded-full bg-[var(--bg-subtle)]">
              <div
                className="h-full rounded-full bg-[var(--accent)]"
                style={{ width: `${Math.min(100, aligned.coverage_ratio * 100).toFixed(1)}%` }}
              />
            </div>
          </div>
          <div>
            <div className="vk-stat-label">Matched line</div>
            <div className="vk-stat-value mt-1 truncate">{aligned.matched_line_id}</div>
          </div>
          <div>
            <div className="vk-stat-label">Divergences</div>
            <div className="vk-stat-value mt-1">
              {aligned.route_divergences.length}{" "}
              <span className="font-normal text-[var(--text-muted)]">
                interval{aligned.route_divergences.length === 1 ? "" : "s"}
              </span>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
