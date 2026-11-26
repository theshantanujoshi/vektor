"""Spatial progress projection and track-aligned trajectory comparison."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from pydantic import BaseModel, ConfigDict

from runlens.alignment.track_geometry import ReferenceLine, TrackGeometry
from runlens.core.schema import CanonicalRun


class RouteDivergenceInterval(BaseModel):
    """Contiguous stretch where the player exited the physical track corridor."""

    model_config = ConfigDict(frozen=True)

    s_start_m: float
    s_end_m: float
    t_start_ms: int
    t_end_ms: int
    max_radial_offset_m: float


@dataclass(frozen=True)
class AlignedTrajectory:
    """Run projected and resampled onto the uniform track progress grid."""

    run_id: str
    comparability_key: str
    matched_line_id: str
    s_grid_m: np.ndarray
    t_ms: np.ndarray
    speed_ms: np.ndarray
    speed_kmh: np.ndarray
    lateral_offset_vs_track_m: np.ndarray
    lateral_offset_vs_line_m: np.ndarray
    vertical_offset_m: np.ndarray
    radial_offset_m: np.ndarray
    steer: np.ndarray
    throttle: np.ndarray
    brake: np.ndarray
    slip: np.ndarray
    gear: np.ndarray
    cum_delta_ms: np.ndarray
    speed_delta_kmh: np.ndarray
    pace_delta_ms_per_m: np.ndarray
    alignment_rms_error_m: float
    route_divergences: tuple[RouteDivergenceInterval, ...]
    obs_s_m: np.ndarray
    obs_t_ms: np.ndarray
    covered_s_max_m: float = 0.0
    coverage_ratio: float = 1.0
    completed_track: bool = True


def _find_route_divergences(
    s_proj: np.ndarray,
    t_obs: np.ndarray,
    radial_dists: np.ndarray,
    widths: np.ndarray,
    margin_m: float,
    min_arc_m: float,
) -> tuple[RouteDivergenceInterval, ...]:
    """Detect sustained excursions outside the physical track corridor."""
    out_flags = radial_dists > (widths + margin_m)
    intervals: list[RouteDivergenceInterval] = []
    start_idx: int | None = None

    for i, is_out in enumerate(out_flags):
        if is_out and start_idx is None:
            start_idx = i
        elif not is_out and start_idx is not None:
            end_idx = i - 1
            if float(s_proj[end_idx] - s_proj[start_idx]) >= min_arc_m:
                intervals.append(
                    RouteDivergenceInterval(
                        s_start_m=float(s_proj[start_idx]),
                        s_end_m=float(s_proj[end_idx]),
                        t_start_ms=int(t_obs[start_idx]),
                        t_end_ms=int(t_obs[end_idx]),
                        max_radial_offset_m=float(np.max(radial_dists[start_idx : end_idx + 1])),
                    )
                )
            start_idx = None

    if start_idx is not None:
        end_idx = len(out_flags) - 1
        if float(s_proj[end_idx] - s_proj[start_idx]) >= min_arc_m:
            intervals.append(
                RouteDivergenceInterval(
                    s_start_m=float(s_proj[start_idx]),
                    s_end_m=float(s_proj[end_idx]),
                    t_start_ms=int(t_obs[start_idx]),
                    t_end_ms=int(t_obs[end_idx]),
                    max_radial_offset_m=float(np.max(radial_dists[start_idx : end_idx + 1])),
                )
            )
    return tuple(intervals)


def _select_best_reference_line(
    track: TrackGeometry,
    player_pts_on_grid: np.ndarray,
    non_divergent_mask: np.ndarray,
) -> ReferenceLine:
    """Match player to the closest valid racing-line cluster inside the track corridor."""
    lines = track.valid_lines
    if len(lines) == 1:
        return lines[0]

    mask = non_divergent_mask if np.any(non_divergent_mask) else np.ones(len(track.s_grid_m), bool)
    best_line = lines[0]
    best_dist = float("inf")
    for line in lines:
        sq_dist = np.sum((player_pts_on_grid[mask] - line.points[mask]) ** 2, axis=1)
        rms = float(np.sqrt(np.mean(sq_dist)))
        if rms < best_dist:
            best_dist = rms
            best_line = line
    return best_line


def align_run_to_track(
    run: CanonicalRun,
    track: TrackGeometry,
    *,
    corridor_margin_m: float = 4.0,
    min_divergence_arc_m: float = 15.0,
) -> AlignedTrajectory:
    """Align a player or reference run onto TrackGeometry by spatial track progress."""
    if run.context.comparability_key() != track.comparability_key:
        raise ValueError(
            f"Cannot align run {run.run_id} ({run.context.comparability_key()}) "
            f"to track ({track.comparability_key})"
        )

    obs = run.observations
    pts = np.array([[o.pos.x, o.pos.y, o.pos.z] for o in obs], dtype=np.float64)
    t_obs = np.array([o.t_ms for o in obs], dtype=np.int64)
    respawn_times = {
        (e.t_start_ms, e.t_end_ms) for e in run.events if e.event_type == "respawn"
    }

    s_grid = track.s_grid_m
    centerline = track.centerline_points
    normals = track.normals
    n_grid = len(s_grid)
    ds = float(np.median(np.diff(s_grid)))

    s_proj = np.empty(len(obs), dtype=np.float64)
    lat_track = np.empty(len(obs), dtype=np.float64)
    vert_off = np.empty(len(obs), dtype=np.float64)
    horiz_dists = np.empty(len(obs), dtype=np.float64)
    matched_widths = np.empty(len(obs), dtype=np.float64)

    k_prev = 0
    for i in range(len(obs)):
        is_respawn_reset = any(t0 <= obs[i].t_ms <= t1 + 200 for t0, t1 in respawn_times)
        if i == 0:
            lo, hi = 0, min(n_grid, 50)
        elif is_respawn_reset:
            lo, hi = 0, n_grid
        else:
            dt_s = max(0.016, (obs[i].t_ms - obs[i - 1].t_ms) / 1000.0)
            step = max(12, int(obs[i].speed_ms * dt_s * 2.5 / ds) + 5)
            lo = max(0, k_prev - 2)
            hi = min(n_grid, k_prev + step)

        window = centerline[lo:hi]
        dists = np.linalg.norm(window - pts[i], axis=1)
        k = lo + int(np.argmin(dists))
        k_prev = k

        s_est = s_grid[k]
        if k < n_grid - 1:
            seg = centerline[k + 1] - centerline[k]
            seg_len2 = float(np.dot(seg, seg))
            if seg_len2 > 1e-9:
                u = float(np.clip(np.dot(pts[i] - centerline[k], seg) / seg_len2, 0.0, 1.0))
                s_est = s_grid[k] + u * float(s_grid[k + 1] - s_grid[k])
        if i > 0 and not is_respawn_reset and s_est < s_proj[i - 1]:
            s_est = s_proj[i - 1]

        s_proj[i] = s_est
        delta_vec = pts[i] - centerline[k]
        lat_track[i] = float(np.dot(delta_vec, normals[k]))
        vert_off[i] = float(delta_vec[1])
        # Check physical track corridor horizontally so vertical jumps/loops do not false-trigger.
        horiz_dists[i] = float(np.hypot(delta_vec[0], delta_vec[2]))
        matched_widths[i] = float(track.corridor_half_width_m[k])

    route_divs = _find_route_divergences(
        s_proj, t_obs, horiz_dists, matched_widths, corridor_margin_m, min_divergence_arc_m
    )

    # Monotonic envelope over respawn backtracks: keep strictly increasing progress samples.
    keep_indices: list[int] = []
    max_s = -1e9
    for i in range(len(obs)):
        if s_proj[i] > max_s + 1e-4:
            keep_indices.append(i)
            max_s = s_proj[i]

    idx_arr = np.array(keep_indices, dtype=int)
    s_u = s_proj[idx_arr]
    t_u = t_obs[idx_arr].astype(np.float64)
    pts_u = pts[idx_arr]
    lat_u = lat_track[idx_arr]
    vert_u = vert_off[idx_arr]
    rad_u = horiz_dists[idx_arr]
    spd_u = np.array([obs[j].speed_ms for j in idx_arr], dtype=np.float64)
    str_u = np.array([float(obs[j].inputs.get("steer", 0.0)) for j in idx_arr], dtype=np.float64)
    thr_u = np.array([float(obs[j].inputs.get("throttle", 0.0)) for j in idx_arr], dtype=np.float64)
    brk_u = np.array([float(obs[j].inputs.get("brake", 0.0)) for j in idx_arr], dtype=np.float64)
    slp_u = np.array(
        [float(obs[j].extras.get("mean_slip", 0.0)) for j in idx_arr], dtype=np.float64
    )
    ger_u = np.array([float(obs[j].extras.get("gear", 1)) for j in idx_arr], dtype=np.float64)

    pts_grid = np.column_stack([np.interp(s_grid, s_u, pts_u[:, d]) for d in range(3)])
    t_grid = np.interp(s_grid, s_u, t_u)
    spd_grid = np.interp(s_grid, s_u, spd_u)
    lat_grid = np.interp(s_grid, s_u, lat_u)
    vert_grid = np.interp(s_grid, s_u, vert_u)
    rad_grid = np.interp(s_grid, s_u, rad_u)
    str_grid = np.interp(s_grid, s_u, str_u)
    thr_grid = np.interp(s_grid, s_u, thr_u)
    brk_grid = np.interp(s_grid, s_u, brk_u)
    slp_grid = np.interp(s_grid, s_u, slp_u)
    ger_grid = np.round(np.interp(s_grid, s_u, ger_u))

    non_div_mask = np.ones(n_grid, dtype=bool)
    for div in route_divs:
        non_div_mask &= ~((s_grid >= div.s_start_m) & (s_grid <= div.s_end_m))

    covered_s_max = float(np.max(s_proj))
    total_len = max(1.0, track.total_length_m)
    coverage_ratio = float(np.clip(covered_s_max / total_len, 0.0, 1.0))
    completed_track = (covered_s_max >= total_len - 15.0) or (coverage_ratio >= 0.95)

    ref_line = _select_best_reference_line(track, pts_grid, non_div_mask)
    lat_vs_line = lat_grid - ref_line.lateral_offsets_vs_track_m
    cum_delta_ms = t_grid - ref_line.t_ms
    speed_delta_kmh = (spd_grid - ref_line.speed_ms) * 3.6
    pace_delta = np.gradient(cum_delta_ms, s_grid)

    line_res = np.linalg.norm(pts_grid - ref_line.points, axis=1)
    valid_err_mask = non_div_mask & (s_grid <= covered_s_max + 1e-6)
    rms_err = float(
        np.sqrt(np.mean(line_res[valid_err_mask] ** 2))
        if np.any(valid_err_mask)
        else np.mean(rad_grid)
    )

    return AlignedTrajectory(
        run_id=run.run_id,
        comparability_key=run.context.comparability_key(),
        matched_line_id=ref_line.line_id,
        s_grid_m=s_grid,
        t_ms=t_grid,
        speed_ms=spd_grid,
        speed_kmh=spd_grid * 3.6,
        lateral_offset_vs_track_m=lat_grid,
        lateral_offset_vs_line_m=lat_vs_line,
        vertical_offset_m=vert_grid,
        radial_offset_m=rad_grid,
        steer=str_grid,
        throttle=thr_grid,
        brake=brk_grid,
        slip=slp_grid,
        gear=ger_grid,
        cum_delta_ms=cum_delta_ms,
        speed_delta_kmh=speed_delta_kmh,
        pace_delta_ms_per_m=pace_delta,
        alignment_rms_error_m=rms_err,
        route_divergences=route_divs,
        obs_s_m=s_proj,
        obs_t_ms=t_obs.astype(np.float64),
        covered_s_max_m=covered_s_max,
        coverage_ratio=coverage_ratio,
        completed_track=completed_track,
    )
