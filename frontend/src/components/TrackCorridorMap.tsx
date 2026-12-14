import { referenceLabel } from "./displayLabels";
import { useMemo } from "react";
import type {
  AlignedSeriesDTO,
  PerformanceAttribution,
  TrackCorridorDTO,
} from "../types/vektor";
import { findNearestGridIndex } from "../hooks/useSyncedProgress";

import { segmentLabel } from "./segmentLabel";
import "./comparison.css";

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
  const pad = 20;

  const projection = useMemo(() => {
    const allPts: [number, number][] = [
      ...track.centerline_xz,
      ...track.valid_lines.flatMap((line) => line.points_xz),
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
        if (!pt) return null;
        const [sx, sy] = projection.toSvg(pt);
        return { id: a.attribution_id, seg: a.segment_id, s: a.onset_s_m, sx, sy };
      })
      .filter((x): x is NonNullable<typeof x> => x !== null);
  }, [attributions, track, aligned, projection]);

  const segment = track.segments.find((item) => item.segment_id === selectedSegmentId);
  const segmentIndex = segment ? findNearestGridIndex(track.s_grid_m, (segment.s_start_m + segment.s_end_m) / 2) : null;
  const marked = segmentIndex !== null ? track.centerline_xz[segmentIndex] : null;
  const mark = marked ? projection.toSvg(marked) : null;
  const segmentPaths = useMemo(() => track.segments.map((seg) => {
    const points = track.centerline_xz.filter((_, i) => track.s_grid_m[i] >= seg.s_start_m && track.s_grid_m[i] <= seg.s_end_m);
    return { segment: seg, points: toPointsAttr(points) };
  }), [track, projection]);

  const nearestDistance = (e: React.MouseEvent<SVGSVGElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const scale = Math.min(rect.width / width, rect.height / height);
    if (!scale) return null;
    // Account for viewBox letterboxing inside the diagram.
    const px = (e.clientX - rect.left - (rect.width - width * scale) / 2) / scale;
    const py = (e.clientY - rect.top - (rect.height - height * scale) / 2) / scale;
    let bestIdx = -1;
    let bestDist = (20 / scale) ** 2;
    track.centerline_xz.forEach((point, index) => {
      const [sx, sy] = projection.toSvg(point);
      const d = (sx - px) ** 2 + (sy - py) ** 2;
      if (d < bestDist) {
        bestDist = d;
        bestIdx = index;
      }
    });
    return track.s_grid_m[bestIdx] ?? null;
  };

  const start = track.centerline_xz[0];
  const end = track.centerline_xz.at(-1);
  const startPoint = start && projection.toSvg(start);
  const finishPoint = end && projection.toSvg(end);
  const refPaths = useMemo(() => track.valid_lines.map((line) => ({
    id: line.line_id, points: toPointsAttr(line.points_xz),
  })), [track, projection]);
  const playerPath = useMemo(() => aligned ? toPointsAttr(aligned.player_xz) : null, [aligned, projection]);
  const markLabel = segment ? segmentLabel(segment.segment_id) : "";
  return (
    <section aria-label="2D Track Corridor and Valid Racing Lines" className="route-pane">
      <div className="comparison-pane-header">
        <h2>Track map</h2><span className="route-length">{track.total_length_m.toLocaleString(undefined, {maximumFractionDigits: 0})} m</span>
      </div>
      {startPoint && finishPoint ? (
        <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label="2D Track corridor and racing lines map"
          onPointerMove={(event) => onHoverS(nearestDistance(event))} onPointerLeave={() => onHoverS(null)}
          onClick={(event) => {
            const s = nearestDistance(event);
            if (s === null) return;
            const hit = track.segments.find((seg) => s >= seg.s_start_m && s <= seg.s_end_m);
            if (hit) onSelectSegment(hit.segment_id);
          }} className="route-plot">
          <polygon points={corridorPolygon} fill="var(--bg-subtle)" stroke="var(--border-strong)" strokeWidth={1.5} />
          {segmentPaths.map(({segment: seg, points}) => (
            <polyline key={seg.segment_id} points={points} fill="none"
              stroke={seg.segment_id === selectedSegmentId ? "var(--text-primary)" : SURFACE_COLORS[seg.dominant_surface] ?? "#64748b"}
              strokeWidth={seg.segment_id === selectedSegmentId ? 7 : 1.8}
              opacity={seg.segment_id === selectedSegmentId ? 0.35 : 0.48}
              strokeLinecap="round" strokeLinejoin="round">
              <title>{segmentLabel(seg.segment_id)} · {seg.dominant_surface}</title>
            </polyline>
          ))}
          {refPaths.map((line, i) => (
            <polyline key={line.id} points={line.points} fill="none" stroke="var(--text-secondary)"
              opacity={line.id === aligned?.matched_line_id ? 1 : 0.65}
              strokeWidth={line.id === aligned?.matched_line_id ? 2.5 : 1.7} strokeDasharray={i % 2 ? "3 4" : "6 4"}
              strokeLinecap="round"><title>{referenceLabel(line.id)}</title></polyline>
          ))}
          {playerPath && <polyline points={playerPath} fill="none" stroke="var(--accent)" strokeWidth={2.6}
            strokeLinejoin="round" strokeLinecap="round"><title>This lap</title></polyline>}
          {divergencePaths.map((points, i) => (
            <polyline key={i} points={points} fill="none" stroke="var(--danger)" strokeWidth={3} strokeDasharray="8 2 2 2" />
          ))}
          {onsetMarkers.map((m) => (
            <g key={m.id}><circle cx={m.sx} cy={m.sy} r={4.5} fill="var(--warning)" stroke="white" strokeWidth={1.5} />
              <title>{segmentLabel(m.seg)} · loss begins at {Math.round(m.s)} m</title></g>
          ))}
          <circle cx={startPoint[0]} cy={startPoint[1]} r={4} fill="white" stroke="var(--text-primary)" strokeWidth={2} />
          <text className="route-label" x={Math.max(4, Math.min(width - 36, startPoint[0] + 7))}
            y={Math.min(height - 2, startPoint[1] + 15)}>Start</text>
          <rect x={finishPoint[0] - 3.5} y={finishPoint[1] - 3.5} width={7} height={7}
            fill="var(--text-primary)" stroke="white" strokeWidth={1} />
          <text className="route-label" x={Math.max(4, Math.min(width - 42, finishPoint[0] + 7))}
            y={Math.max(12, finishPoint[1] - 7)}>Finish</text>
          {mark && segment && (
            <g className="selected-route-label">
              <circle cx={mark[0]} cy={mark[1]} r={5} fill="white" stroke="var(--accent)" strokeWidth={2.5} />
              <text x={mark[0] + (mark[0] > width / 2 ? -9 : 9)} y={Math.max(16, mark[1] - 8)}
                textAnchor={mark[0] > width / 2 ? "end" : "start"}>{markLabel.length > 24 ? markLabel.slice(0, 21) + "…" : markLabel}</text>
            </g>
          )}
          {hoverPoint && <circle cx={hoverPoint[0]} cy={hoverPoint[1]} r={5.5} fill="var(--accent)" stroke="white" strokeWidth={2} />}
        </svg>
      ) : <p className="route-empty">Track geometry is unavailable for this reference.</p>}
      <ul className="trace-key" aria-label="Track map lines">
        {aligned && <li><i style={{borderColor: "var(--accent)"}} />This lap</li>}
        {refPaths.map((line) => <li key={line.id}><i style={{borderTopStyle: "dashed"}} />
          {referenceLabel(line.id)}{line.id === aligned?.matched_line_id && refPaths.length > 1 ? " (matched)" : ""}</li>)}
        {onsetMarkers.length > 0 && <li><i className="onset-key" />Loss onset</li>}
        {divergencePaths.length > 0 && <li><i style={{borderColor: "var(--danger)", borderTopStyle: "dotted"}} />Divergence</li>}
      </ul>
      {track.segments.length > 0 && <label className="route-picker">Inspect segment
        <select value={selectedSegmentId && track.segments.some((s) => s.segment_id === selectedSegmentId) ? selectedSegmentId : ""}
          onChange={(event) => {
            const id = event.target.value || selectedSegmentId;
            if (id) onSelectSegment(id);
          }}>
          <option value="">Whole lap</option>{track.segments.map((seg) =>
            <option key={seg.segment_id} value={seg.segment_id}>{segmentLabel(seg.segment_id)} · {Math.round(seg.s_start_m)}–{Math.round(seg.s_end_m)} m</option>
          )}
        </select>
      </label>}
      {aligned && (
        <dl className="route-stats">
          <div><dt>Coverage</dt><dd>{Math.round(aligned.coverage_ratio * 100)}% <small>({Math.round(aligned.covered_s_max_m)} m)</small></dd></div>
          <div><dt>Matched line</dt><dd>{referenceLabel(aligned.matched_line_id)}</dd></div>
          <div><dt>Divergences</dt><dd>{aligned.route_divergences.length}</dd></div>
        </dl>
      )}
    </section>
  );
}
