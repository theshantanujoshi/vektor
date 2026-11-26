import { useMemo } from "react";
import type {
  AlignedSeriesDTO,
  PerformanceAttribution,
  TrackCorridorDTO,
} from "../types/runlens";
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
  asphalt: "#475569",
  dirt: "#d97706",
  grass: "#16a34a",
  ice: "#38bdf8",
  plastic: "#ec4899",
};

const LINE_COLORS = ["#f59e0b", "#a78bfa", "#2dd4bf"];

export function TrackCorridorMap({
  track,
  aligned,
  attributions,
  hoveredS,
  onHoverS,
  selectedSegmentId,
  onSelectSegment,
}: TrackCorridorMapProps) {
  const width = 540;
  const height = 340;
  const pad = 26;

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

  return (
    <div className="rounded border border-slate-800 bg-[#111822] p-3">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold text-slate-100">
            Track Corridor &amp; Valid Racing Lines
          </h3>
          <p className="text-xs text-slate-400">
            Map <span className="font-mono text-slate-300">{track.map_or_seed}</span> •{" "}
            {track.total_length_m.toFixed(0)} m • {track.valid_lines.length} valid line cluster(s)
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-300">
          <span className="inline-flex items-center gap-1">
            <span className="h-2 w-4 rounded-sm bg-slate-700" /> Corridor
          </span>
          {track.valid_lines.map((line, i) => (
            <span key={line.line_id} className="inline-flex items-center gap-1">
              <span
                className="h-0.5 w-4"
                style={{ backgroundColor: LINE_COLORS[i % LINE_COLORS.length] }}
              />
              {line.line_id}
              {aligned?.matched_line_id === line.line_id ? " (matched)" : ""}
            </span>
          ))}
          {aligned && (
            <span className="inline-flex items-center gap-1">
              <span className="h-0.5 w-4 bg-sky-400" /> Player
            </span>
          )}
        </div>
      </div>

      <svg
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label="2D Track corridor and racing lines map"
        onPointerMove={handleSvgMove}
        onPointerLeave={() => onHoverS(null)}
        className="h-64 w-full cursor-crosshair rounded bg-[#0b1017]"
      >
        <polygon points={corridorPolygon} fill="#182231" stroke="#334155" strokeWidth={1.2} />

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
              stroke={isSelected ? "#f8fafc" : color}
              strokeWidth={isSelected ? 4 : 2}
              strokeDasharray={seg.kind === "straight" ? "4 3" : undefined}
              opacity={isSelected ? 0.95 : 0.6}
              className="cursor-pointer"
              onClick={() => onSelectSegment(seg.segment_id)}
            />
          );
        })}

        {track.valid_lines.map((line, idx) => (
          <polyline
            key={line.line_id}
            points={toPointsAttr(line.points_xz)}
            fill="none"
            stroke={LINE_COLORS[idx % LINE_COLORS.length]}
            strokeWidth={aligned?.matched_line_id === line.line_id ? 2.2 : 1.4}
            strokeDasharray="6 3"
            opacity={0.9}
          />
        ))}

        {aligned && (
          <polyline
            points={toPointsAttr(aligned.player_xz)}
            fill="none"
            stroke="#38bdf8"
            strokeWidth={2.3}
          />
        )}

        {divergencePaths.map((pts, i) => (
          <polyline key={i} points={pts} fill="none" stroke="#f43f5e" strokeWidth={3.5} />
        ))}

        {onsetMarkers.map((m) => (
          <g key={m.id}>
            <circle cx={m.sx} cy={m.sy} r={5} fill="#f59e0b" stroke="#0b0f14" strokeWidth={1.5} />
            <title>{`${m.seg} deficit onset at s=${m.s.toFixed(0)}m`}</title>
          </g>
        ))}

        {hoverPoint && (
          <circle
            cx={hoverPoint[0]}
            cy={hoverPoint[1]}
            r={5.5}
            fill="#f8fafc"
            stroke="#0284c7"
            strokeWidth={2}
          />
        )}
      </svg>
    </div>
  );
}
