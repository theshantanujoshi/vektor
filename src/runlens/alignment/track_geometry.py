"""Track geometry modeled independently from racing trajectories and valid lines."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from runlens.core.schema import CanonicalRun, DataSource, Provenance


@dataclass(frozen=True)
class ReferenceLine:
    """A valid reference racing trajectory cluster inside the track corridor."""

    line_id: str
    run_ids: tuple[str, ...]
    s_grid_m: np.ndarray
    points: np.ndarray
    lateral_offsets_vs_track_m: np.ndarray
    t_ms: np.ndarray
    speed_ms: np.ndarray
    steer: np.ndarray
    throttle: np.ndarray
    brake: np.ndarray
    slip: np.ndarray
    gear: np.ndarray
    total_time_ms: float


@dataclass(frozen=True)
class TrackGeometry:
    """Physical track corridor and curvature separate from any single player's racing line."""

    map_or_seed: str
    comparability_key: str
    s_grid_m: np.ndarray
    centerline_points: np.ndarray
    tangents: np.ndarray
    normals: np.ndarray
    corridor_half_width_m: np.ndarray
    curvature: np.ndarray
    signed_curvature: np.ndarray
    surfaces: tuple[str, ...]
    valid_lines: tuple[ReferenceLine, ...]
    provenance: Provenance

    @property
    def total_length_m(self) -> float:
        return float(self.s_grid_m[-1])


def _compute_arc_length(points: np.ndarray) -> np.ndarray:
    diffs = np.diff(points, axis=0)
    seg_lengths = np.linalg.norm(diffs, axis=1)
    return np.concatenate(([0.0], np.cumsum(seg_lengths)))


def _resample_polyline(points: np.ndarray, grid_step_m: float) -> tuple[np.ndarray, np.ndarray]:
    arc = _compute_arc_length(points)
    total = float(arc[-1])
    if total <= grid_step_m:
        raise ValueError("Centerline trajectory is too short for spatial grid resampling")
    s_grid = np.arange(0.0, total + 1e-6, grid_step_m, dtype=np.float64)
    if s_grid[-1] > total:
        s_grid[-1] = total
    resampled = np.column_stack(
        [np.interp(s_grid, arc, points[:, dim]) for dim in range(3)]
    )
    return s_grid, resampled


def _compute_frames_and_curvature(
    s_grid: np.ndarray,
    points: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Compute unit tangents, horizontal normals, magnitude curvature, and signed XZ curvature."""
    ds = float(np.median(np.diff(s_grid)))
    grad = np.gradient(points, ds, axis=0)
    norms = np.linalg.norm(grad, axis=1, keepdims=True)
    norms = np.maximum(norms, 1e-8)
    tangents = grad / norms

    # Horizontal normal perpendicular to tangent in XZ plane (Trackmania Y-up).
    xz_tangents = np.column_stack([tangents[:, 0], np.zeros(len(s_grid)), tangents[:, 2]])
    xz_norms = np.linalg.norm(xz_tangents, axis=1, keepdims=True)
    xz_tangents = np.where(
        xz_norms > 1e-6, xz_tangents / np.maximum(xz_norms, 1e-8), [1.0, 0.0, 0.0]
    )
    up_axis = np.array([0.0, 1.0, 0.0])
    normals = np.cross(up_axis, xz_tangents)
    normal_lens = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = normals / np.maximum(normal_lens, 1e-8)

    dt_ds = np.gradient(tangents, ds, axis=0)
    curvature = np.linalg.norm(dt_ds, axis=1)

    # Signed curvature in XZ plane: positive = left turn (+Y cross), negative = right turn.
    dxz_ds = np.gradient(xz_tangents, ds, axis=0)
    cross_y = xz_tangents[:, 2] * dxz_ds[:, 0] - xz_tangents[:, 0] * dxz_ds[:, 2]
    signed_curvature = cross_y
    return tangents, normals, curvature, signed_curvature


def _project_run_channels_to_spine(
    run: CanonicalRun,
    s_grid: np.ndarray,
    centerline: np.ndarray,
    normals: np.ndarray,
) -> dict[str, np.ndarray]:
    """Project a clean reference run onto an established track centerline grid."""
    obs = run.observations
    pts = np.array([[o.pos.x, o.pos.y, o.pos.z] for o in obs], dtype=np.float64)
    n_grid = len(s_grid)
    ds = float(np.median(np.diff(s_grid)))

    s_proj = np.empty(len(obs), dtype=np.float64)
    lat_offsets = np.empty(len(obs), dtype=np.float64)
    k_prev = 0
    for i in range(len(obs)):
        if i == 0:
            lo, hi = 0, min(n_grid, 45)
        else:
            dt_s = max(0.016, (obs[i].t_ms - obs[i - 1].t_ms) / 1000.0)
            step = max(12, int(obs[i].speed_ms * dt_s * 2.5 / ds) + 5)
            lo = max(0, k_prev - 2)
            hi = min(n_grid, k_prev + step)
        window = centerline[lo:hi]
        dists = np.linalg.norm(window - pts[i], axis=1)
        k = lo + int(np.argmin(dists))
        k_prev = k

        # Sub-grid projection along local tangent segment.
        s_est = s_grid[k]
        if k < n_grid - 1:
            seg = centerline[k + 1] - centerline[k]
            seg_len2 = float(np.dot(seg, seg))
            if seg_len2 > 1e-9:
                u = float(np.clip(np.dot(pts[i] - centerline[k], seg) / seg_len2, 0.0, 1.0))
                s_est = s_grid[k] + u * float(s_grid[k + 1] - s_grid[k])
        if i > 0 and s_est < s_proj[i - 1]:
            s_est = s_proj[i - 1]
        s_proj[i] = s_est
        lat_offsets[i] = float(np.dot(pts[i] - centerline[k], normals[k]))

    # Keep strictly increasing s for interpolation.
    unique_mask = np.concatenate(([True], np.diff(s_proj) > 1e-4))
    s_u = s_proj[unique_mask]
    t_arr = np.array([obs[j].t_ms for j in range(len(obs)) if unique_mask[j]], dtype=np.float64)
    pts_u = pts[unique_mask]
    lat_u = lat_offsets[unique_mask]
    speed_u = np.array(
        [obs[j].speed_ms for j in range(len(obs)) if unique_mask[j]], dtype=np.float64
    )
    steer_u = np.array(
        [float(obs[j].inputs.get("steer", 0.0)) for j in range(len(obs)) if unique_mask[j]],
        dtype=np.float64,
    )
    throttle_u = np.array(
        [float(obs[j].inputs.get("throttle", 0.0)) for j in range(len(obs)) if unique_mask[j]],
        dtype=np.float64,
    )
    brake_u = np.array(
        [float(obs[j].inputs.get("brake", 0.0)) for j in range(len(obs)) if unique_mask[j]],
        dtype=np.float64,
    )
    slip_u = np.array(
        [float(obs[j].extras.get("mean_slip", 0.0)) for j in range(len(obs)) if unique_mask[j]],
        dtype=np.float64,
    )
    gear_u = np.array(
        [float(obs[j].extras.get("gear", 1)) for j in range(len(obs)) if unique_mask[j]],
        dtype=np.float64,
    )

    return {
        "s_proj": s_proj,
        "points": np.column_stack([np.interp(s_grid, s_u, pts_u[:, d]) for d in range(3)]),
        "lateral_offsets": np.interp(s_grid, s_u, lat_u),
        "t_ms": np.interp(s_grid, s_u, t_arr),
        "speed_ms": np.interp(s_grid, s_u, speed_u),
        "steer": np.interp(s_grid, s_u, steer_u),
        "throttle": np.interp(s_grid, s_u, throttle_u),
        "brake": np.interp(s_grid, s_u, brake_u),
        "slip": np.interp(s_grid, s_u, slip_u),
        "gear": np.round(np.interp(s_grid, s_u, gear_u)),
    }


def _cluster_valid_lines(
    runs: list[CanonicalRun],
    s_grid: np.ndarray,
    centerline: np.ndarray,
    normals: np.ndarray,
    line_cluster_threshold_m: float,
) -> tuple[ReferenceLine, ...]:
    """Group valid reference runs into distinct racing-line clusters inside the track."""
    projected = [
        (run, _project_run_channels_to_spine(run, s_grid, centerline, normals)) for run in runs
    ]
    # Sort fastest first so representative lines start from top pace.
    projected.sort(key=lambda item: item[0].outcome.total_time_ms)

    clusters: list[list[tuple[CanonicalRun, dict[str, np.ndarray]]]] = []
    for item in projected:
        _, ch = item
        placed = False
        for cluster in clusters:
            rep_lat = cluster[0][1]["lateral_offsets"]
            abs_diff = np.abs(ch["lateral_offsets"] - rep_lat)
            rms_diff = float(np.sqrt(np.mean(abs_diff**2)))
            p95_diff = float(np.percentile(abs_diff, 95))
            if rms_diff <= line_cluster_threshold_m and p95_diff <= line_cluster_threshold_m * 1.6:
                cluster.append(item)
                placed = True
                break
        if not placed:
            clusters.append([item])

    lines: list[ReferenceLine] = []
    for idx, cluster in enumerate(clusters, start=1):
        run_ids = tuple(r.run_id for r, _ in cluster)
        pts_stack = np.stack([ch["points"] for _, ch in cluster], axis=0)
        lat_stack = np.stack([ch["lateral_offsets"] for _, ch in cluster], axis=0)
        t_stack = np.stack([ch["t_ms"] for _, ch in cluster], axis=0)
        spd_stack = np.stack([ch["speed_ms"] for _, ch in cluster], axis=0)
        str_stack = np.stack([ch["steer"] for _, ch in cluster], axis=0)
        thr_stack = np.stack([ch["throttle"] for _, ch in cluster], axis=0)
        brk_stack = np.stack([ch["brake"] for _, ch in cluster], axis=0)
        slp_stack = np.stack([ch["slip"] for _, ch in cluster], axis=0)
        ger_stack = np.stack([ch["gear"] for _, ch in cluster], axis=0)
        total_ms = float(np.median([r.outcome.total_time_ms for r, _ in cluster]))

        lines.append(
            ReferenceLine(
                line_id=f"line_{idx:02d}",
                run_ids=run_ids,
                s_grid_m=s_grid,
                points=np.median(pts_stack, axis=0),
                lateral_offsets_vs_track_m=np.median(lat_stack, axis=0),
                t_ms=np.median(t_stack, axis=0),
                speed_ms=np.median(spd_stack, axis=0),
                steer=np.median(str_stack, axis=0),
                throttle=np.median(thr_stack, axis=0),
                brake=np.median(brk_stack, axis=0),
                slip=np.median(slp_stack, axis=0),
                gear=np.round(np.median(ger_stack, axis=0)),
                total_time_ms=total_ms,
            )
        )
    return tuple(lines)


def build_track_geometry_from_centerline(
    *,
    map_or_seed: str,
    comparability_key: str,
    centerline_points_xyz: np.ndarray,
    corridor_half_width_m: float | np.ndarray,
    reference_runs: list[CanonicalRun],
    surfaces: list[str] | None = None,
    grid_step_m: float = 1.0,
    line_cluster_threshold_m: float = 2.0,
) -> TrackGeometry:
    """Build TrackGeometry from explicit map centerline and corridor width bounds."""
    if not reference_runs:
        raise ValueError("At least one reference run is required to register valid lines")
    for run in reference_runs:
        if run.context.comparability_key() != comparability_key:
            raise ValueError(
                f"Run {run.run_id} comparability_key mismatch against track {comparability_key}"
            )

    s_grid, centerline = _resample_polyline(centerline_points_xyz, grid_step_m)
    tangents, normals, curvature, signed_curvature = _compute_frames_and_curvature(
        s_grid, centerline
    )

    if isinstance(corridor_half_width_m, (int, float)):
        widths = np.full(len(s_grid), float(corridor_half_width_m), dtype=np.float64)
    else:
        raw_w = np.asarray(corridor_half_width_m, dtype=np.float64)
        src_s = np.linspace(0.0, float(s_grid[-1]), len(raw_w))
        widths = np.interp(s_grid, src_s, raw_w)

    if surfaces is None:
        surf_tuple = tuple("asphalt" for _ in range(len(s_grid)))
    else:
        idx = np.round(np.linspace(0, len(surfaces) - 1, len(s_grid))).astype(int)
        surf_tuple = tuple(surfaces[i] for i in idx)

    valid_lines = _cluster_valid_lines(
        reference_runs, s_grid, centerline, normals, line_cluster_threshold_m
    )

    return TrackGeometry(
        map_or_seed=map_or_seed,
        comparability_key=comparability_key,
        s_grid_m=s_grid,
        centerline_points=centerline,
        tangents=tangents,
        normals=normals,
        corridor_half_width_m=widths,
        curvature=curvature,
        signed_curvature=signed_curvature,
        surfaces=surf_tuple,
        valid_lines=valid_lines,
        provenance=Provenance(
            source=DataSource.MAP_GEOMETRY,
            adapter_id="runlens.track_geometry",
            adapter_version="0.1.0",
            confidence=0.99,
            evidence_refs=[r.run_id for r in reference_runs],
            note="Physical track corridor and curvature from explicit centerline geometry.",
        ),
    )


def infer_track_geometry_from_runs(
    reference_runs: list[CanonicalRun],
    *,
    corridor_half_width_m: float = 8.5,
    grid_step_m: float = 1.0,
    line_cluster_threshold_m: float = 2.0,
) -> TrackGeometry:
    """Infer TrackGeometry conservatively from clean runs when map centerline is unavailable."""
    if not reference_runs:
        raise ValueError("At least one reference run is required to infer TrackGeometry")
    clean_runs = [r for r in reference_runs if r.outcome.valid_run] or reference_runs
    comp_key = clean_runs[0].context.comparability_key()
    for run in clean_runs:
        if run.context.comparability_key() != comp_key:
            raise ValueError("All reference runs must share the same comparability_key")

    # Seed spine from fastest clean run, then average projected points across all clean runs.
    fastest = min(clean_runs, key=lambda r: r.outcome.total_time_ms)
    seed_pts = np.array(
        [[o.pos.x, o.pos.y, o.pos.z] for o in fastest.observations], dtype=np.float64
    )
    s_grid, seed_centerline = _resample_polyline(seed_pts, grid_step_m)
    _, seed_normals, _, _ = _compute_frames_and_curvature(s_grid, seed_centerline)

    if len(clean_runs) > 1:
        proj_pts = [
            _project_run_channels_to_spine(r, s_grid, seed_centerline, seed_normals)["points"]
            for r in clean_runs
        ]
        avg_pts = np.mean(np.stack(proj_pts, axis=0), axis=0)
        s_grid, centerline = _resample_polyline(avg_pts, grid_step_m)
    else:
        centerline = seed_centerline

    tangents, normals, curvature, signed_curvature = _compute_frames_and_curvature(
        s_grid, centerline
    )

    # Expand corridor width if valid reference runs reach wider laterally.
    fastest_proj = _project_run_channels_to_spine(fastest, s_grid, centerline, normals)
    projected_lats = [np.abs(fastest_proj["lateral_offsets"])] + [
        np.abs(_project_run_channels_to_spine(r, s_grid, centerline, normals)["lateral_offsets"])
        for r in clean_runs
        if r.run_id != fastest.run_id
    ]
    max_ref_lat = np.max(np.stack(projected_lats, axis=0), axis=0)
    widths = np.maximum(float(corridor_half_width_m), max_ref_lat + 2.5)

    obs0 = fastest.observations
    s_obs = fastest_proj["s_proj"]
    right_idx = np.clip(np.searchsorted(s_obs, s_grid), 0, len(obs0) - 1)
    left_idx = np.maximum(0, right_idx - 1)
    choose_left = np.abs(s_grid - s_obs[left_idx]) <= np.abs(s_obs[right_idx] - s_grid)
    obs_indices = np.where(choose_left, left_idx, right_idx).astype(int)
    surf_tuple = tuple(str(obs0[i].extras.get("surface", "asphalt")) for i in obs_indices)

    valid_lines = _cluster_valid_lines(
        clean_runs, s_grid, centerline, normals, line_cluster_threshold_m
    )

    return TrackGeometry(
        map_or_seed=clean_runs[0].context.map_or_seed,
        comparability_key=comp_key,
        s_grid_m=s_grid,
        centerline_points=centerline,
        tangents=tangents,
        normals=normals,
        corridor_half_width_m=widths,
        curvature=curvature,
        signed_curvature=signed_curvature,
        surfaces=surf_tuple,
        valid_lines=valid_lines,
        provenance=Provenance(
            source=DataSource.DERIVED,
            adapter_id="runlens.track_geometry",
            adapter_version="0.1.0",
            confidence=0.80 if len(clean_runs) >= 3 else 0.65,
            evidence_refs=[r.run_id for r in clean_runs],
            note="Track corridor inferred conservatively from clean reference trajectories.",
        ),
    )
