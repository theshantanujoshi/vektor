"""Closed-loop coaching hypothesis formulation and empirical validation."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np
from scipy.stats import t as student_t

from runlens.alignment.segments import TrackSegment, compute_segment_outcomes
from runlens.alignment.spatial import AlignedTrajectory
from runlens.core.schema import (
    AttributionFactor,
    BehaviorPredicate,
    CanonicalRun,
    CoachingHypothesis,
    DataSource,
    HypothesisStatus,
    PerformanceAttribution,
    Provenance,
    SegmentOutcome,
)

if TYPE_CHECKING:
    from runlens.alignment.track_geometry import TrackGeometry


def _extract_outcome_metric(outcome: SegmentOutcome, metric_key: str) -> float:
    if metric_key == "exit_speed_kmh":
        return outcome.exit_speed_kmh
    if metric_key == "entry_speed_kmh":
        return outcome.entry_speed_kmh
    if metric_key == "min_speed_kmh":
        return outcome.min_speed_kmh
    if metric_key == "mean_abs_lateral_offset_m":
        return outcome.mean_abs_lateral_offset_m
    if metric_key in outcome.metrics:
        return outcome.metrics[metric_key]
    raise KeyError(f"Metric '{metric_key}' not present in SegmentOutcome {outcome.outcome_id}")


def _build_predicates_for_attribution(
    attr: PerformanceAttribution,
    p_seg: SegmentOutcome,
    ref_segs: list[SegmentOutcome],
) -> tuple[list[BehaviorPredicate], str, str]:
    """Create testable BehaviorPredicates and practice drill for a ranked attribution."""
    ref_exit = float(np.median([s.exit_speed_kmh for s in ref_segs]))

    if attr.primary_factor == AttributionFactor.BRAKING_PROFILE:
        p_ov = p_seg.metrics.get("brake_overlap_ms", 0.0)
        r_ov = float(np.median([s.metrics.get("brake_overlap_ms", 0.0) for s in ref_segs]))
        target_ov = r_ov + 0.35 * max(0.0, p_ov - r_ov)
        preds = [
            BehaviorPredicate(
                metric_key="brake_overlap_ms",
                operator="le",
                target_low=round(target_ov, 1),
                baseline_value=round(p_ov, 1),
                unit="ms",
            ),
            BehaviorPredicate(
                metric_key="exit_speed_kmh",
                operator="ge",
                target_low=round(
                    p_seg.exit_speed_kmh + 0.45 * max(0.0, ref_exit - p_seg.exit_speed_kmh), 1
                ),
                baseline_value=round(p_seg.exit_speed_kmh, 1),
                unit="km/h",
            ),
        ]
        statement = (
            f"In {attr.segment_id}, reducing brake-while-steering overlap from {p_ov:.0f} ms "
            f"to <= {target_ov:.0f} ms is hypothesized to raise exit speed and recover "
            f"{attr.deficit_ms_low:.0f}–{attr.deficit_ms_high:.0f} ms."
        )
        drill = (
            f"Finish primary braking earlier before peak turn-in at {attr.segment_id}; "
            f"keep brake overlap <= {target_ov:.0f} ms and exit >= {preds[1].target_low:.1f} km/h."
        )
        return preds, statement, drill

    if attr.primary_factor == AttributionFactor.LINE_GEOMETRY:
        p_apex = p_seg.metrics.get("apex_abs_lateral_offset_m", p_seg.mean_abs_lateral_offset_m)
        r_apex = float(
            np.median(
                [
                    s.metrics.get("apex_abs_lateral_offset_m", s.mean_abs_lateral_offset_m)
                    for s in ref_segs
                ]
            )
        )
        target_lat = max(0.8, r_apex + 0.35 * max(0.0, p_apex - r_apex))
        preds = [
            BehaviorPredicate(
                metric_key="apex_abs_lateral_offset_m",
                operator="le",
                target_low=round(target_lat, 2),
                baseline_value=round(p_apex, 2),
                unit="m",
            )
        ]
        statement = (
            f"In {attr.segment_id}, tightening apex lateral offset from {p_apex:.2f} m to "
            f"<= {target_lat:.2f} m is hypothesized to recover "
            f"{attr.deficit_ms_low:.0f}–{attr.deficit_ms_high:.0f} ms."
        )
        drill = (
            f"Commit earlier toward the inner apex in {attr.segment_id} "
            f"(target offset <= {target_lat:.2f} m from matched reference line)."
        )
        return preds, statement, drill

    if attr.primary_factor == AttributionFactor.THROTTLE_DEFICIT:
        p_thr = p_seg.metrics.get("throttle_ratio", 1.0)
        r_thr = float(np.median([s.metrics.get("throttle_ratio", 1.0) for s in ref_segs]))
        target_thr = min(1.0, p_thr + 0.55 * max(0.0, r_thr - p_thr))
        preds = [
            BehaviorPredicate(
                metric_key="throttle_ratio",
                operator="ge",
                target_low=round(target_thr, 3),
                baseline_value=round(p_thr, 3),
                unit="ratio",
            )
        ]
        statement = (
            f"In {attr.segment_id}, raising full-throttle ratio from {p_thr:.2f} to "
            f">= {target_thr:.2f} is hypothesized to recover "
            f"{attr.deficit_ms_low:.0f}–{attr.deficit_ms_high:.0f} ms."
        )
        drill = (
            f"Eliminate mid-exit throttle lifts in {attr.segment_id} "
            f"(target full throttle >= {target_thr:.0%})."
        )
        return preds, statement, drill

    if attr.primary_factor == AttributionFactor.STEERING_SLIP_INSTABILITY:
        p_rev = p_seg.metrics.get("steer_reversal_rate", 0.0)
        r_rev = float(np.median([s.metrics.get("steer_reversal_rate", 0.0) for s in ref_segs]))
        target_rev = max(0.6, r_rev + 0.4 * max(0.0, p_rev - r_rev))
        preds = [
            BehaviorPredicate(
                metric_key="steer_reversal_rate",
                operator="le",
                target_low=round(target_rev, 2),
                baseline_value=round(p_rev, 2),
                unit="reversals/s",
            )
        ]
        statement = (
            f"In {attr.segment_id}, smoothing steering inputs from {p_rev:.2f}/s to "
            f"<= {target_rev:.2f}/s is hypothesized to reduce slip loss and recover "
            f"{attr.deficit_ms_low:.0f}–{attr.deficit_ms_high:.0f} ms."
        )
        drill = (
            f"Hold one continuous steering arc through {attr.segment_id} "
            f"(reversals <= {target_rev:.2f}/s)."
        )
        return preds, statement, drill

    # Entry carryover or fallback segment pace improvement target.
    target_exit = p_seg.exit_speed_kmh + 0.45 * max(1.0, ref_exit - p_seg.exit_speed_kmh)
    preds = [
        BehaviorPredicate(
            metric_key="exit_speed_kmh",
            operator="ge",
            target_low=round(target_exit, 1),
            baseline_value=round(p_seg.exit_speed_kmh, 1),
            unit="km/h",
        )
    ]
    statement = (
        f"In {attr.segment_id}, raising exit speed to >= {target_exit:.1f} km/h "
        f"is hypothesized to cut {attr.deficit_ms_low:.0f}–{attr.deficit_ms_high:.0f} ms."
    )
    drill = f"Focus on clean carry speed out of {attr.segment_id} (exit >= {target_exit:.1f} km/h)."
    return preds, statement, drill


def generate_hypotheses(
    *,
    attributions: list[PerformanceAttribution],
    player_run: CanonicalRun,
    player_aligned: AlignedTrajectory,
    ref_runs: list[CanonicalRun],
    ref_aligned_list: list[AlignedTrajectory],
    segments: list[TrackSegment],
    baseline_run_ids: list[str] | None = None,
    max_hypotheses: int = 3,
    track: TrackGeometry | None = None,
    track_snapshot_id: str | None = None,
) -> list[CoachingHypothesis]:
    """Generate falsifiable CoachingHypothesis objects from rank-1 segment attributions."""
    matched_ref_pairs = list(zip(ref_runs, ref_aligned_list, strict=True))
    if track is not None:
        matched_line = next(
            (line for line in track.valid_lines if line.line_id == player_aligned.matched_line_id),
            None,
        )
        if matched_line is not None:
            mids = set(matched_line.run_ids)
            filtered = [(r, a) for r, a in matched_ref_pairs if r.run_id in mids]
            if filtered:
                matched_ref_pairs = filtered

    player_outs = {
        o.segment_id: o for o in compute_segment_outcomes(player_run, player_aligned, segments)
    }
    ref_outs_by_seg: dict[str, list[SegmentOutcome]] = {}
    for r, a in matched_ref_pairs:
        for out in compute_segment_outcomes(r, a, segments):
            ref_outs_by_seg.setdefault(out.segment_id, []).append(out)

    hypotheses: list[CoachingHypothesis] = []
    base_ids = baseline_run_ids or [player_run.run_id]

    for attr in attributions:
        if attr.rank != 1:
            continue
        if attr.primary_factor in (
            AttributionFactor.ROUTE_DIVERGENCE,
            AttributionFactor.INCIDENT_RESPAWN,
            AttributionFactor.UNEXPLAINED,
        ):
            continue

        p_seg = player_outs[attr.segment_id]
        r_segs = ref_outs_by_seg[attr.segment_id]
        preds, statement, drill = _build_predicates_for_attribution(attr, p_seg, r_segs)

        gain_low = max(0.0, attr.deficit_ms_low * 0.5)
        gain_high = max(gain_low, attr.deficit_ms_high * 0.85)

        hypotheses.append(
            CoachingHypothesis(
                hypothesis_id=f"hyp_{player_run.run_id}_{attr.segment_id}",
                comparability_key=attr.comparability_key,
                segment_id=attr.segment_id,
                attribution_id=attr.attribution_id,
                statement=statement,
                expected_gain_ms_low=round(gain_low, 1),
                expected_gain_ms_high=round(gain_high, 1),
                target_predicates=preds,
                recommended_drill=drill,
                status=HypothesisStatus.PROPOSED,
                baseline_run_ids=base_ids,
                track_snapshot_id=track_snapshot_id,
                provenance=Provenance(
                    source=DataSource.INFERRED,
                    adapter_id="runlens.hypothesis",
                    adapter_version="0.1.0",
                    confidence=attr.provenance.confidence,
                    evidence_refs=[attr.attribution_id],
                ),
            )
        )
        if len(hypotheses) >= max_hypotheses:
            break

    return hypotheses


def compute_empirical_noise_threshold(
    baseline_times_ms: list[float],
    median_seg_ms: float,
    *,
    n_followup: int = 2,
    min_practical_ms: float = 25.0,
    min_practical_ratio: float = 0.005,
) -> tuple[float, float, float, str]:
    """Derive empirical 95% baseline noise margin and practical effect threshold."""
    minimum_practical = max(min_practical_ms, min_practical_ratio * max(1.0, median_seg_ms))
    n_base = len(baseline_times_ms)

    if n_base >= 3:
        arr = np.asarray(baseline_times_ms, dtype=np.float64)
        med = float(np.median(arr))
        mad = float(np.median(np.abs(arr - med)))
        sigma_robust = 1.4826 * mad
        sigma_std = float(np.std(arr, ddof=1))
        sigma = max(sigma_robust, sigma_std, 1e-6)
        t_crit = float(student_t.ppf(0.975, df=n_base - 1))
        se_diff = sigma * math.sqrt((1.0 / n_base) + (1.0 / max(1, n_followup)))
        baseline_noise_95 = t_crit * se_diff
        noise_source = "empirical_baseline_t95"
    else:
        baseline_noise_95 = max(40.0, 0.015 * max(1.0, median_seg_ms))
        noise_source = "small_sample_fallback"

    required_threshold = max(baseline_noise_95, minimum_practical)
    return (
        float(required_threshold),
        float(baseline_noise_95),
        float(minimum_practical),
        noise_source,
    )


def evaluate_hypothesis(
    hypothesis: CoachingHypothesis,
    baseline_outcomes: list[SegmentOutcome],
    followup_outcomes: list[SegmentOutcome],
    *,
    min_adhered_runs: int = 2,
    min_practical_ms: float = 25.0,
    min_practical_ratio: float = 0.005,
    exit_speed_tolerance_kmh: float = 1.0,
) -> CoachingHypothesis:
    """Evaluate follow-up runs for behavioral adherence and empirical performance gain."""
    valid_baseline = [
        o for o in baseline_outcomes if o.segment_id == hypothesis.segment_id and o.valid_segment
    ]
    if not valid_baseline:
        valid_baseline = [o for o in baseline_outcomes if o.segment_id == hypothesis.segment_id]
    if not valid_baseline:
        raise ValueError(f"No baseline outcomes found for segment {hypothesis.segment_id}")

    baseline_times = [o.elapsed_ms for o in valid_baseline]
    baseline_median_ms = float(np.median(baseline_times))
    baseline_exit_kmh = float(np.median([o.exit_speed_kmh for o in valid_baseline]))

    seg_followups = [o for o in followup_outcomes if o.segment_id == hypothesis.segment_id]
    valid_followups = [o for o in seg_followups if o.valid_segment]
    invalid_count = len(seg_followups) - len(valid_followups)

    adhered: list[SegmentOutcome] = []
    non_adhered: list[SegmentOutcome] = []
    for out in valid_followups:
        passed = all(
            pred.is_satisfied(_extract_outcome_metric(out, pred.metric_key))
            for pred in hypothesis.target_predicates
        )
        if passed:
            adhered.append(out)
        else:
            non_adhered.append(out)

    required_ms, noise_95_ms, min_pract_ms, noise_source = compute_empirical_noise_threshold(
        baseline_times,
        baseline_median_ms,
        n_followup=max(1, len(adhered)),
        min_practical_ms=min_practical_ms,
        min_practical_ratio=min_practical_ratio,
    )

    adhered_exit_kmh = (
        float(np.median([o.exit_speed_kmh for o in adhered])) if adhered else baseline_exit_kmh
    )
    exit_speed_preserved = adhered_exit_kmh >= (baseline_exit_kmh - exit_speed_tolerance_kmh)

    if len(adhered) < min_adhered_runs:
        status = (
            HypothesisStatus.INCONCLUSIVE
            if invalid_count >= 2 and len(valid_followups) == 0
            else HypothesisStatus.NOT_EXECUTED
        )
        observed_effect = (
            baseline_median_ms - float(np.median([o.elapsed_ms for o in adhered]))
            if adhered
            else 0.0
        )
    else:
        adhered_times = [o.elapsed_ms for o in adhered]
        observed_effect = baseline_median_ms - float(np.median(adhered_times))
        if observed_effect > required_ms and exit_speed_preserved:
            status = HypothesisStatus.SUPPORTED
        elif len(adhered) >= 3 and observed_effect <= 0.0:
            status = HypothesisStatus.REFUTED
        else:
            status = HypothesisStatus.INCONCLUSIVE

    primary_pred = hypothesis.target_predicates[0]
    adhered_metric_med = (
        float(np.median([_extract_outcome_metric(o, primary_pred.metric_key) for o in adhered]))
        if adhered
        else primary_pred.baseline_value
    )

    return hypothesis.model_copy(
        update={
            "status": status,
            "followup_run_ids": [o.run_id for o in seg_followups],
            "evaluation_summary": {
                "baseline_runs": len(valid_baseline),
                "followup_valid_runs": len(valid_followups),
                "followup_invalid_runs": invalid_count,
                "adhered_runs": len(adhered),
                "non_adhered_runs": len(non_adhered),
                "baseline_median_ms": round(baseline_median_ms, 2),
                "observed_effect_ms": round(observed_effect, 2),
                "baseline_noise_95_ms": round(noise_95_ms, 2),
                "minimum_practical_effect_ms": round(min_pract_ms, 2),
                "required_threshold_ms": round(required_ms, 2),
                "noise_source": noise_source,
                "exit_speed_preserved": exit_speed_preserved,
                "adhered_exit_speed_kmh": round(adhered_exit_kmh, 2),
                "baseline_exit_speed_kmh": round(baseline_exit_kmh, 2),
                "primary_metric_key": primary_pred.metric_key,
                "adhered_metric_median": round(adhered_metric_med, 3),
            },
        }
    )
