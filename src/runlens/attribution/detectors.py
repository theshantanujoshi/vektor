"""Physics-grounded deterministic detectors for segment performance gaps."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.stats import pearsonr

from runlens.alignment.segments import TrackSegment
from runlens.alignment.spatial import AlignedTrajectory
from runlens.alignment.track_geometry import ReferenceLine
from runlens.core.schema import AttributionFactor, SegmentOutcome


@dataclass(frozen=True)
class FactorSignal:
    """Normalized strength and supporting observables for one explanation candidate."""

    factor: AttributionFactor
    score: float
    evidence_metrics: dict[str, float]
    summary_clause: str


def detect_deficit_onset(
    aligned: AlignedTrajectory,
    segment: TrackSegment,
    *,
    speed_threshold_kmh: float = -1.5,
) -> tuple[float, float]:
    """Walk upstream from peak deficit in segment to find where speed loss truly begins."""
    s_grid = aligned.s_grid_m
    mask = (s_grid >= segment.s_start_m - 1e-6) & (s_grid <= segment.s_end_m + 1e-6)
    indices = np.where(mask)[0]
    if len(indices) == 0:
        return segment.s_start_m, 0.0

    i0, i1 = int(indices[0]), int(indices[-1])
    seg_speed_delta = aligned.speed_delta_kmh[i0 : i1 + 1]
    min_delta = float(np.min(seg_speed_delta))
    if min_delta > speed_threshold_kmh:
        return segment.s_start_m, 0.0

    # Start walking backward from the peak speed loss inside the segment.
    peak_idx = i0 + int(np.argmin(seg_speed_delta))
    onset_idx = peak_idx
    recovery_streak = 0
    for idx in range(peak_idx, -1, -1):
        if aligned.speed_delta_kmh[idx] <= speed_threshold_kmh:
            onset_idx = idx
            recovery_streak = 0
        else:
            recovery_streak += 1
            if recovery_streak >= 4:
                break

    onset_s_m = float(s_grid[onset_idx])
    offset_before = max(0.0, float(segment.s_start_m - onset_s_m))
    return onset_s_m, offset_before


def estimate_carryover_vs_intrinsic(
    player_seg: SegmentOutcome,
    ref_line: ReferenceLine,
    segment: TrackSegment,
) -> tuple[float, float, float]:
    """Separate entry-speed carryover loss from intrinsic execution loss in segment."""
    s_grid = ref_line.s_grid_m
    mask = (s_grid >= segment.s_start_m - 1e-6) & (s_grid <= segment.s_end_m + 1e-6)
    indices = np.where(mask)[0]
    if len(indices) == 0:
        return 0.0, 0.0, 0.0
    i0, i1 = int(indices[0]), int(indices[-1])

    ref_t_seg = float(ref_line.t_ms[i1] - ref_line.t_ms[i0])
    total_seg_delta = float(player_seg.elapsed_ms - ref_t_seg)
    ref_entry_ms = float(ref_line.speed_ms[i0])
    player_entry_ms = float(player_seg.entry_speed_kmh / 3.6)
    dv_entry = player_entry_ms - ref_entry_ms

    if total_seg_delta <= 0.0 or dv_entry >= -0.3:
        return 0.0, total_seg_delta, ref_t_seg

    seg_s = s_grid[i0 : i1 + 1]
    seg_ref_v = np.maximum(4.0, ref_line.speed_ms[i0 : i1 + 1])
    seg_len = max(20.0, segment.s_end_m - segment.s_start_m)
    decay = np.exp(-(seg_s - segment.s_start_m) / max(60.0, seg_len * 0.85))
    v_carry = np.maximum(4.0, seg_ref_v + dv_entry * decay)
    ds = float(np.median(np.diff(s_grid)))

    carry_ms = float(1000.0 * np.sum(((1.0 / v_carry) - (1.0 / seg_ref_v)) * ds))
    carry_ms = min(max(0.0, carry_ms), max(0.0, total_seg_delta))
    intrinsic_ms = total_seg_delta - carry_ms
    return carry_ms, intrinsic_ms, ref_t_seg


def _reference_segment_baselines(
    ref_aligned_list: list[AlignedTrajectory],
    ref_outcomes_by_run: dict[str, dict[str, SegmentOutcome]],
    segment: TrackSegment,
) -> dict[str, float]:
    """Aggregate median reference segment metrics across comparable reference runs."""
    outs = [
        ref_outcomes_by_run[r.run_id][segment.segment_id]
        for r in ref_aligned_list
        if r.run_id in ref_outcomes_by_run and segment.segment_id in ref_outcomes_by_run[r.run_id]
    ]
    return {
        "elapsed_ms": float(np.median([o.elapsed_ms for o in outs])),
        "entry_speed_kmh": float(np.median([o.entry_speed_kmh for o in outs])),
        "min_speed_kmh": float(np.median([o.min_speed_kmh for o in outs])),
        "exit_speed_kmh": float(np.median([o.exit_speed_kmh for o in outs])),
        "path_length_m": float(np.median([o.path_length_m for o in outs])),
        "mean_abs_lateral_offset_m": float(
            np.median([o.mean_abs_lateral_offset_m for o in outs])
        ),
        "brake_duration_ms": float(
            np.median([o.metrics.get("brake_duration_ms", 0.0) for o in outs])
        ),
        "brake_overlap_ms": float(
            np.median([o.metrics.get("brake_overlap_ms", 0.0) for o in outs])
        ),
        "throttle_ratio": float(
            np.median([o.metrics.get("throttle_ratio", 1.0) for o in outs])
        ),
        "steer_reversal_rate": float(
            np.median([o.metrics.get("steer_reversal_rate", 0.0) for o in outs])
        ),
        "apex_abs_lateral_offset_m": float(
            np.median([o.metrics.get("apex_abs_lateral_offset_m", 0.0) for o in outs])
        ),
        "mean_slip": float(np.median([o.metrics.get("mean_slip", 0.0) for o in outs])),
    }


def _history_correlation(
    history_outcomes: list[SegmentOutcome],
    metric_key: str,
) -> float | None:
    """Compute within-player correlation between a candidate feature and segment time."""
    valid = [o for o in history_outcomes if o.valid_segment and metric_key in o.metrics]
    if len(valid) < 4:
        return None
    xs = np.array([o.metrics[metric_key] for o in valid], dtype=np.float64)
    ys = np.array([o.elapsed_ms for o in valid], dtype=np.float64)
    if float(np.std(xs)) < 1e-6 or float(np.std(ys)) < 1e-6:
        return None
    corr, _ = pearsonr(xs, ys)
    return float(corr) if np.isfinite(corr) else None


def extract_factor_scores(
    player_seg: SegmentOutcome,
    player_aligned: AlignedTrajectory,
    ref_line: ReferenceLine,
    ref_aligned_list: list[AlignedTrajectory],
    ref_outcomes_by_run: dict[str, dict[str, SegmentOutcome]],
    segment: TrackSegment,
    player_history_outcomes: list[SegmentOutcome] | None = None,
) -> list[FactorSignal]:
    """Score all candidate physical explanations for a segment time deficit."""
    ref_base = _reference_segment_baselines(ref_aligned_list, ref_outcomes_by_run, segment)
    carry_ms, intrinsic_ms, _ = estimate_carryover_vs_intrinsic(player_seg, ref_line, segment)
    seg_delta_ms = float(player_seg.elapsed_ms - ref_base["elapsed_ms"])

    div_overlap = any(
        not (d.s_end_m < segment.s_start_m or d.s_start_m > segment.s_end_m)
        for d in player_aligned.route_divergences
    )

    signals: list[FactorSignal] = []

    # 1. Corridor route divergence.
    if div_overlap:
        signals.append(
            FactorSignal(
                factor=AttributionFactor.ROUTE_DIVERGENCE,
                score=10.0,
                evidence_metrics={"corridor_exit_flag": 1.0, "segment_delta_ms": seg_delta_ms},
                summary_clause="Trajectory exited the physical track corridor in this segment.",
            )
        )

    # 2. Wall impact / respawn incidents.
    if player_seg.incident_count > 0:
        signals.append(
            FactorSignal(
                factor=AttributionFactor.INCIDENT_RESPAWN,
                score=8.0 + float(player_seg.incident_count),
                evidence_metrics={
                    "incident_count": float(player_seg.incident_count),
                    "segment_delta_ms": seg_delta_ms,
                },
                summary_clause=(
                    f"{player_seg.incident_count} wall impact/respawn event(s) disrupted momentum."
                ),
            )
        )

    # 3. Braking profile mismatch (extended brake overlap into turn / excessive speed scrub).
    p_brk_ov = player_seg.metrics.get("brake_overlap_ms", 0.0)
    r_brk_ov = ref_base["brake_overlap_ms"]
    p_brk_dur = player_seg.metrics.get("brake_duration_ms", 0.0)
    r_brk_dur = ref_base["brake_duration_ms"]
    ov_delta = p_brk_ov - r_brk_ov
    dur_delta = p_brk_dur - r_brk_dur
    min_spd_drop = max(0.0, ref_base["min_speed_kmh"] - player_seg.min_speed_kmh)
    exit_spd_drop = max(0.0, ref_base["exit_speed_kmh"] - player_seg.exit_speed_kmh)
    has_extra_brake = p_brk_dur > 80.0 and (ov_delta > 40.0 or dur_delta > 40.0)
    brk_score = (
        max(0.0, ov_delta) / 90.0
        + max(0.0, dur_delta) / 140.0
        + (min_spd_drop / 12.0 if has_extra_brake else 0.0)
    )
    if brk_score > 0.25:
        metrics = {
            "brake_overlap_delta_ms": ov_delta,
            "brake_duration_delta_ms": dur_delta,
            "min_speed_delta_kmh": player_seg.min_speed_kmh - ref_base["min_speed_kmh"],
            "exit_speed_delta_kmh": player_seg.exit_speed_kmh - ref_base["exit_speed_kmh"],
        }
        if player_history_outcomes:
            corr = _history_correlation(player_history_outcomes, "brake_overlap_ms")
            if corr is not None:
                metrics["matched_corr_r"] = corr
                if corr > 0.45:
                    brk_score *= 1.15
        signals.append(
            FactorSignal(
                factor=AttributionFactor.BRAKING_PROFILE,
                score=float(brk_score),
                evidence_metrics=metrics,
                summary_clause=(
                    f"Braking overlap into steering is {ov_delta:+.0f} ms "
                    f"(total brake {dur_delta:+.0f} ms) with exit speed "
                    f"{exit_spd_drop:+.1f} km/h lower."
                ),
            )
        )

    # 4. Line geometry deviation inside corridor.
    p_lat = player_seg.metrics.get(
        "apex_abs_lateral_offset_m", player_seg.mean_abs_lateral_offset_m
    )
    r_lat = ref_base["apex_abs_lateral_offset_m"]
    extra_path_m = max(0.0, player_seg.path_length_m - ref_base["path_length_m"])
    lat_excess = max(
        0.0, player_seg.mean_abs_lateral_offset_m - ref_base["mean_abs_lateral_offset_m"]
    )
    apex_lat_excess = max(0.0, p_lat - r_lat)
    line_score = lat_excess / 1.1 + apex_lat_excess / 1.3 + extra_path_m / 2.5
    if line_score > 0.25:
        metrics = {
            "mean_lateral_offset_m": player_seg.mean_abs_lateral_offset_m,
            "apex_lateral_offset_m": p_lat,
            "extra_path_length_m": extra_path_m,
            "exit_speed_delta_kmh": player_seg.exit_speed_kmh - ref_base["exit_speed_kmh"],
        }
        if player_history_outcomes:
            corr = _history_correlation(player_history_outcomes, "apex_abs_lateral_offset_m")
            if corr is not None:
                metrics["matched_corr_r"] = corr
                if corr > 0.45:
                    line_score *= 1.15
        signals.append(
            FactorSignal(
                factor=AttributionFactor.LINE_GEOMETRY,
                score=float(line_score),
                evidence_metrics=metrics,
                summary_clause=(
                    f"Racing line averaged {player_seg.mean_abs_lateral_offset_m:.2f} m from "
                    f"matched line (apex offset {p_lat:.2f} m, +{extra_path_m:.1f} m path)."
                ),
            )
        )

    # 5. Throttle hesitation / incomplete exit commitment.
    p_thr = player_seg.metrics.get("throttle_ratio", 1.0)
    r_thr = ref_base["throttle_ratio"]
    thr_deficit = max(0.0, r_thr - p_thr)
    if thr_deficit > 0.04:
        thr_score = thr_deficit / 0.08 + exit_spd_drop / 15.0
        signals.append(
            FactorSignal(
                factor=AttributionFactor.THROTTLE_DEFICIT,
                score=float(thr_score),
                evidence_metrics={
                    "throttle_ratio_delta": p_thr - r_thr,
                    "exit_speed_delta_kmh": player_seg.exit_speed_kmh - ref_base["exit_speed_kmh"],
                },
                summary_clause=(
                    f"Full-throttle commitment was {thr_deficit * 100:.1f}% lower than references."
                ),
            )
        )

    # 6. Steering instability / wheel slip excess.
    p_rev = player_seg.metrics.get("steer_reversal_rate", 0.0)
    r_rev = ref_base["steer_reversal_rate"]
    p_slip = player_seg.metrics.get("mean_slip", 0.0)
    r_slip = ref_base["mean_slip"]
    rev_excess = max(0.0, p_rev - r_rev)
    slip_excess = max(0.0, p_slip - r_slip)
    stab_score = rev_excess / 1.5 + slip_excess / 0.12
    if stab_score > 0.35:
        signals.append(
            FactorSignal(
                factor=AttributionFactor.STEERING_SLIP_INSTABILITY,
                score=float(stab_score),
                evidence_metrics={
                    "steer_reversal_rate_delta": rev_excess,
                    "mean_slip_delta": slip_excess,
                },
                summary_clause=(
                    f"Elevated steering corrections ({rev_excess:+.2f}/s) and "
                    f"wheel slip ({slip_excess:+.3f})."
                ),
            )
        )

    # 7. Entry carryover from upstream segment exit.
    carry_ratio = carry_ms / max(1.0, seg_delta_ms) if seg_delta_ms > 20.0 else 0.0
    if carry_ratio >= 0.45:
        signals.append(
            FactorSignal(
                factor=AttributionFactor.ENTRY_CARRYOVER,
                score=float(carry_ratio * 2.2),
                evidence_metrics={
                    "entry_speed_delta_kmh": (
                        player_seg.entry_speed_kmh - ref_base["entry_speed_kmh"]
                    ),
                    "carryover_ms": carry_ms,
                    "intrinsic_ms": intrinsic_ms,
                    "carryover_share_ratio": carry_ratio,
                },
                summary_clause=(
                    f"Approximately {carry_ratio * 100:.0f}% of segment deficit carries over from "
                    f"entering {ref_base['entry_speed_kmh'] - player_seg.entry_speed_kmh:.1f} "
                    "km/h slower."
                ),
            )
        )

    if not signals:
        signals.append(
            FactorSignal(
                factor=AttributionFactor.UNEXPLAINED,
                score=0.1,
                evidence_metrics={"segment_delta_ms": seg_delta_ms},
                summary_clause=(
                    "Small cumulative pace difference without a single dominant input anomaly."
                ),
            )
        )

    signals.sort(key=lambda s: s.score, reverse=True)
    return signals
