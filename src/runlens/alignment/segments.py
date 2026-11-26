"""Curvature-based track partitioning and Layer 4 segment outcomes."""

from __future__ import annotations

from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict

from runlens.alignment.spatial import AlignedTrajectory
from runlens.alignment.track_geometry import TrackGeometry
from runlens.core.schema import CanonicalRun, DataSource, Provenance, SegmentOutcome

SegmentKind = Literal["straight", "corner", "chicane"]
TurnDirection = Literal["left", "right", "mixed", "none"]


class TrackSegment(BaseModel):
    """Contiguous track partition covering [s_start_m, s_end_m] for outcome comparison."""

    model_config = ConfigDict(frozen=True)

    segment_id: str
    index: int
    kind: SegmentKind
    s_start_m: float
    s_end_m: float
    peak_curvature: float
    turn_direction: TurnDirection
    dominant_surface: str


def _smooth_array(values: np.ndarray, window: int = 7) -> np.ndarray:
    if len(values) < window:
        return values.copy()
    kernel = np.ones(window, dtype=np.float64) / float(window)
    return np.convolve(values, kernel, mode="same")


def _dominant_surface(surfaces: tuple[str, ...], i0: int, i1: int) -> str:
    slice_s = surfaces[i0 : i1 + 1]
    if not slice_s:
        return "asphalt"
    counts: dict[str, int] = {}
    for s in slice_s:
        counts[s] = counts.get(s, 0) + 1
    return max(counts, key=counts.__getitem__)


def partition_segments(
    track: TrackGeometry,
    *,
    min_corner_curvature: float = 0.012,
    min_segment_m: float = 25.0,
    merge_gap_m: float = 18.0,
) -> list[TrackSegment]:
    """Deterministically partition track arc length into continuous straight/corner segments."""
    s_grid = track.s_grid_m
    n = len(s_grid)
    abs_k = _smooth_array(np.abs(track.curvature), window=7)
    signed_k = _smooth_array(track.signed_curvature, window=7)

    is_corner = abs_k >= min_corner_curvature

    # Extract raw corner runs [start_idx, end_idx].
    corner_spans: list[list[int]] = []
    cur_start: int | None = None
    for i, flag in enumerate(is_corner):
        if flag and cur_start is None:
            cur_start = i
        elif not flag and cur_start is not None:
            corner_spans.append([cur_start, i - 1])
            cur_start = None
    if cur_start is not None:
        corner_spans.append([cur_start, n - 1])

    # Merge nearby corner spans across short gaps (e.g. chicanes or compound turns).
    merged_corners: list[list[int]] = []
    for span in corner_spans:
        if float(s_grid[span[1]] - s_grid[span[0]]) < 8.0:
            continue
        if merged_corners and float(s_grid[span[0]] - s_grid[merged_corners[-1][1]]) <= merge_gap_m:
            merged_corners[-1][1] = span[1]
        else:
            merged_corners.append(span)

    # Build contiguous straight + corner segments covering [0, n-1].
    raw_blocks: list[tuple[str, int, int]] = []
    cursor = 0
    for c0, c1 in merged_corners:
        if c0 > cursor:
            raw_blocks.append(("straight", cursor, c0))
        raw_blocks.append(("corner", c0, c1))
        cursor = c1
    if cursor < n - 1:
        raw_blocks.append(("straight", cursor, n - 1))
    if not raw_blocks:
        raw_blocks = [("straight", 0, n - 1)]

    # Absorb slivers shorter than min_segment_m into adjacent segments.
    clean_blocks: list[tuple[str, int, int]] = []
    for kind, i0, i1 in raw_blocks:
        length = float(s_grid[i1] - s_grid[i0])
        if clean_blocks and length < min_segment_m:
            prev_kind, p0, _ = clean_blocks[-1]
            clean_blocks[-1] = (prev_kind, p0, i1)
        else:
            clean_blocks.append((kind, i0, i1))
    if len(clean_blocks) > 1:
        first_kind, f0, f1 = clean_blocks[0]
        if float(s_grid[f1] - s_grid[f0]) < min_segment_m:
            second_kind, _, s1 = clean_blocks[1]
            clean_blocks = [(second_kind, f0, s1), *clean_blocks[2:]]

    segments: list[TrackSegment] = []
    for idx, (kind_raw, i0, i1) in enumerate(clean_blocks, start=1):
        seg_k = abs_k[i0 : i1 + 1]
        seg_sk = signed_k[i0 : i1 + 1]
        peak_k = float(np.max(seg_k))
        if kind_raw == "straight":
            kind: SegmentKind = "straight"
            turn_dir: TurnDirection = "none"
        else:
            pos_k = float(np.max(seg_sk))
            neg_k = float(np.min(seg_sk))
            if pos_k > min_corner_curvature * 0.7 and neg_k < -min_corner_curvature * 0.7:
                kind = "chicane"
                turn_dir = "mixed"
            elif abs(pos_k) >= abs(neg_k):
                kind = "corner"
                turn_dir = "left"
            else:
                kind = "corner"
                turn_dir = "right"

        suffix = kind if turn_dir in ("none", "mixed") else f"{kind}_{turn_dir}"
        segments.append(
            TrackSegment(
                segment_id=f"seg_{idx:02d}_{suffix}",
                index=idx,
                kind=kind,
                s_start_m=float(s_grid[i0]),
                s_end_m=float(s_grid[i1]),
                peak_curvature=peak_k,
                turn_direction=turn_dir,
                dominant_surface=_dominant_surface(track.surfaces, i0, i1),
            )
        )
    return segments


def compute_segment_outcomes(
    run: CanonicalRun,
    aligned: AlignedTrajectory,
    segments: list[TrackSegment],
) -> list[SegmentOutcome]:
    """Compute Layer 4 SegmentOutcome metrics from spatially aligned trajectory & observations."""
    s_grid = aligned.s_grid_m
    obs = run.observations
    obs_pts = np.array([[o.pos.x, o.pos.y, o.pos.z] for o in obs], dtype=np.float64)

    outcomes: list[SegmentOutcome] = []
    for seg in segments:
        mask = (s_grid >= seg.s_start_m - 1e-6) & (s_grid <= seg.s_end_m + 1e-6)
        indices = np.where(mask)[0]
        if len(indices) == 0:
            continue
        i0, i1 = int(indices[0]), int(indices[-1])

        t_start = float(aligned.t_ms[i0])
        t_end = float(aligned.t_ms[i1])
        elapsed_ms = max(0.0, t_end - t_start)

        seg_speeds_kmh = aligned.speed_kmh[i0 : i1 + 1]
        entry_kmh = float(seg_speeds_kmh[0])
        min_kmh = float(np.min(seg_speeds_kmh))
        exit_kmh = float(seg_speeds_kmh[-1])
        min_grid_idx = i0 + int(np.argmin(seg_speeds_kmh))

        # True 3D observation path length in segment span, excluding respawn teleports.
        obs_mask = (aligned.obs_s_m >= seg.s_start_m) & (aligned.obs_s_m <= seg.s_end_m)
        obs_idx = np.where(obs_mask)[0]
        if len(obs_idx) >= 2:
            seg_pts = obs_pts[obs_idx]
            step_dists = np.linalg.norm(np.diff(seg_pts, axis=0), axis=1)
            step_dts = np.maximum(0.005, np.diff([obs[int(j)].t_ms for j in obs_idx]) / 1000.0)
            step_max_m = np.maximum(
                14.0, np.array([obs[int(j)].speed_ms for j in obs_idx[1:]]) * step_dts * 3.5
            )
            path_len = float(np.sum(step_dists[step_dists <= step_max_m]))
        else:
            path_len = float(seg.s_end_m - seg.s_start_m)

        mean_abs_lat = float(np.mean(np.abs(aligned.lateral_offset_vs_line_m[i0 : i1 + 1])))
        apex_abs_lat = float(abs(aligned.lateral_offset_vs_line_m[min_grid_idx]))

        # Compute observation-level input timings cleanly inside [t_start, t_end].
        seg_obs_pairs = [(idx, o) for idx, o in enumerate(obs) if t_start <= o.t_ms <= t_end]
        seg_obs = [o for _, o in seg_obs_pairs]
        if len(seg_obs) >= 2:
            dts = np.diff([o.t_ms for o in seg_obs])
            dts = np.append(dts, float(np.median(dts)))
            brakes = np.array([float(o.inputs.get("brake", 0.0)) for o in seg_obs])
            steers = np.array([float(o.inputs.get("steer", 0.0)) for o in seg_obs])
            throttles = np.array([float(o.inputs.get("throttle", 0.0)) for o in seg_obs])
            slips = np.array([float(o.extras.get("mean_slip", 0.0)) for o in seg_obs])

            brake_mask = brakes > 0.1
            overlap_mask = brake_mask & (np.abs(steers) > 0.25)
            brake_dur_ms = float(np.sum(dts[brake_mask]))
            brake_overlap_ms = float(np.sum(dts[overlap_mask]))
            throttle_ratio = float(np.sum(dts[throttles > 0.85]) / max(1.0, float(np.sum(dts))))
            mean_slip = float(np.mean(slips))

            nz_steer = steers[np.abs(steers) > 0.1]
            reversals = int(np.sum(np.diff(np.sign(nz_steer)) != 0)) if len(nz_steer) >= 2 else 0
            steer_rev_rate = float(reversals / max(0.1, elapsed_ms / 1000.0))

            brake_obs_indices = np.where(brake_mask)[0]
            if len(brake_obs_indices) > 0:
                obs_pos_in_all = seg_obs_pairs[int(brake_obs_indices[0])][0]
                brake_onset_rel_m = float(aligned.obs_s_m[obs_pos_in_all] - seg.s_start_m)
            else:
                brake_onset_rel_m = -1.0
        else:
            brake_dur_ms = 0.0
            brake_overlap_ms = 0.0
            throttle_ratio = float(np.mean(aligned.throttle[i0 : i1 + 1] > 0.85))
            mean_slip = float(np.mean(aligned.slip[i0 : i1 + 1]))
            steer_rev_rate = 0.0
            brake_onset_rel_m = -1.0

        # Incidents, corridor divergence, and track coverage inside segment.
        incidents = [
            e
            for e in run.events
            if e.event_type in ("wall_impact", "respawn")
            and not (e.t_end_ms < t_start or e.t_start_ms > t_end)
        ]
        div_overlap = any(
            not (d.s_end_m < seg.s_start_m or d.s_start_m > seg.s_end_m)
            for d in aligned.route_divergences
        )
        reached_segment = seg.s_end_m <= aligned.covered_s_max_m + 5.0
        valid_seg = (len(incidents) == 0) and (not div_overlap) and reached_segment

        outcomes.append(
            SegmentOutcome(
                outcome_id=f"{run.run_id}_{seg.segment_id}",
                run_id=run.run_id,
                segment_id=seg.segment_id,
                segment_kind=seg.kind,
                s_start_m=seg.s_start_m,
                s_end_m=seg.s_end_m,
                elapsed_ms=elapsed_ms,
                entry_speed_kmh=entry_kmh,
                min_speed_kmh=min_kmh,
                exit_speed_kmh=exit_kmh,
                path_length_m=path_len,
                mean_abs_lateral_offset_m=mean_abs_lat,
                incident_count=len(incidents),
                valid_segment=valid_seg,
                metrics={
                    "brake_duration_ms": brake_dur_ms,
                    "brake_overlap_ms": brake_overlap_ms,
                    "brake_onset_rel_m": brake_onset_rel_m,
                    "throttle_ratio": throttle_ratio,
                    "steer_reversal_rate": steer_rev_rate,
                    "apex_abs_lateral_offset_m": apex_abs_lat,
                    "mean_slip": mean_slip,
                },
                provenance=Provenance(
                    source=DataSource.DERIVED,
                    adapter_id="runlens.segments",
                    adapter_version="0.1.0",
                    confidence=0.95 if valid_seg else 0.75,
                    evidence_refs=[run.run_id],
                ),
            )
        )
    return outcomes
