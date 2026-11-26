"""Ranked, bounded performance attribution engine (never asserts hard causality)."""

from __future__ import annotations

import numpy as np

from runlens.alignment.segments import TrackSegment, compute_segment_outcomes
from runlens.alignment.spatial import AlignedTrajectory
from runlens.alignment.track_geometry import TrackGeometry
from runlens.attribution.detectors import (
    detect_deficit_onset,
    estimate_carryover_vs_intrinsic,
    extract_factor_scores,
)
from runlens.core.schema import (
    CanonicalRun,
    DataSource,
    PerformanceAttribution,
    Provenance,
    SegmentOutcome,
    SupportLabel,
)


def _compute_deficit_bounds(
    player_elapsed_ms: float,
    ref_elapsed_list: list[float],
    alignment_rms_m: float,
) -> tuple[float, float, float, float]:
    """Compute [low, median, high] deficit range and sample-based confidence multiplier."""
    deltas = np.array([player_elapsed_ms - r for r in ref_elapsed_list], dtype=np.float64)
    med = float(np.median(deltas))
    n = len(deltas)
    align_uncertainty_ms = max(12.0, alignment_rms_m * 18.0)

    if n >= 3:
        low = float(np.percentile(deltas, 25)) - align_uncertainty_ms * 0.5
        high = float(np.percentile(deltas, 75)) + align_uncertainty_ms * 0.5
        sample_conf = 0.90
    elif n == 2:
        spread = max(abs(deltas[1] - deltas[0]) * 0.6, abs(med) * 0.15, align_uncertainty_ms)
        low = med - spread
        high = med + spread
        sample_conf = 0.78
    else:
        spread = max(abs(med) * 0.22, align_uncertainty_ms * 1.5, 25.0)
        low = med - spread
        high = med + spread
        sample_conf = 0.65

    low = min(low, med)
    high = max(high, med)
    return low, med, high, sample_conf


def attribute_performance_gaps(
    *,
    player_run: CanonicalRun,
    player_aligned: AlignedTrajectory,
    track: TrackGeometry,
    ref_runs: list[CanonicalRun],
    ref_aligned_list: list[AlignedTrajectory],
    segments: list[TrackSegment],
    player_history_runs: list[tuple[CanonicalRun, AlignedTrajectory]] | None = None,
    min_reportable_deficit_ms: float = 35.0,
) -> list[PerformanceAttribution]:
    """Produce ranked, uncertainty-bounded attribution hypotheses per losing segment."""
    comp_key = player_run.context.comparability_key()
    player_outcomes = {
        o.segment_id: o for o in compute_segment_outcomes(player_run, player_aligned, segments)
    }
    ref_outcomes_by_run: dict[str, dict[str, SegmentOutcome]] = {
        r.run_id: {o.segment_id: o for o in compute_segment_outcomes(r, a, segments)}
        for r, a in zip(ref_runs, ref_aligned_list, strict=True)
    }

    history_by_seg: dict[str, list[SegmentOutcome]] = {}
    if player_history_runs:
        for h_run, h_aligned in player_history_runs:
            if h_run.run_id == player_run.run_id:
                continue
            for out in compute_segment_outcomes(h_run, h_aligned, segments):
                history_by_seg.setdefault(out.segment_id, []).append(out)

    ref_line = next(
        line for line in track.valid_lines if line.line_id == player_aligned.matched_line_id
    )
    matched_ids = set(ref_line.run_ids)
    matched_ref_runs = [r for r in ref_runs if r.run_id in matched_ids] or ref_runs
    matched_ref_aligned = [a for a in ref_aligned_list if a.run_id in matched_ids] or (
        ref_aligned_list
    )

    attributions: list[PerformanceAttribution] = []
    for seg in segments:
        if seg.segment_id not in player_outcomes:
            continue
        p_seg = player_outcomes[seg.segment_id]
        if seg.s_end_m > player_aligned.covered_s_max_m + 5.0:
            continue
        ref_elapsed_list = [
            ref_outcomes_by_run[r.run_id][seg.segment_id].elapsed_ms for r in matched_ref_runs
        ]
        low_ms, med_ms, high_ms, sample_conf = _compute_deficit_bounds(
            p_seg.elapsed_ms, ref_elapsed_list, player_aligned.alignment_rms_error_m
        )
        if med_ms < min_reportable_deficit_ms:
            continue

        onset_s_m, onset_before_m = detect_deficit_onset(player_aligned, seg)
        carry_ms, intrinsic_ms, _ = estimate_carryover_vs_intrinsic(p_seg, ref_line, seg)
        hist_outs = [o for o in history_by_seg.get(seg.segment_id, []) if o.valid_segment]

        signals = extract_factor_scores(
            p_seg,
            player_aligned,
            ref_line,
            matched_ref_aligned,
            ref_outcomes_by_run,
            seg,
            player_history_outcomes=hist_outs,
        )

        top = signals[0]
        alt_factors = [s.factor for s in signals[1:3] if s.score >= top.score * 0.40]

        align_penalty = min(0.25, player_aligned.alignment_rms_error_m * 0.03)
        corr = top.evidence_metrics.get("matched_corr_r")
        hist_boost = 0.06 if (corr is not None and corr > 0.5) else 0.0
        conf = float(np.clip(sample_conf - align_penalty + hist_boost, 0.35, 0.95))

        support_label: SupportLabel = (
            "low_confidence_signal" if conf < 0.55 else "most_supported_explanation"
        )

        merged_metrics = dict(top.evidence_metrics)
        merged_metrics["carryover_ms"] = carry_ms
        merged_metrics["intrinsic_ms"] = intrinsic_ms
        merged_metrics["segment_delta_ms"] = med_ms

        summary = (
            f"Most supported explanation ({top.factor.value}, confidence {conf:.2f}, "
            f"based on {len(matched_ref_runs)} comparable reference run(s)"
            + (f" and {len(hist_outs)} prior player run(s)" if hist_outs else "")
            + f"): accounts for an estimated {low_ms:.0f}–{high_ms:.0f} ms deficit in "
            f"{seg.segment_id} (median {med_ms:.0f} ms). {top.summary_clause}"
        )
        if onset_before_m >= 5.0:
            summary += (
                f" Speed deficit begins {onset_before_m:.1f} m before segment entry "
                f"(at s={onset_s_m:.1f} m)."
            )

        attributions.append(
            PerformanceAttribution(
                attribution_id=f"{player_run.run_id}_{seg.segment_id}_rank1",
                target_run_id=player_run.run_id,
                reference_run_ids=[r.run_id for r in matched_ref_runs],
                comparability_key=comp_key,
                segment_id=seg.segment_id,
                rank=1,
                support_label=support_label,
                deficit_ms_low=low_ms,
                deficit_ms_median=med_ms,
                deficit_ms_high=high_ms,
                onset_s_m=onset_s_m,
                onset_offset_before_segment_m=onset_before_m,
                primary_factor=top.factor,
                alternative_factors=alt_factors,
                sample_size_refs=len(matched_ref_runs),
                sample_size_player_history=len(hist_outs),
                evidence_metrics=merged_metrics,
                explanation_summary=summary,
                provenance=Provenance(
                    source=DataSource.INFERRED,
                    adapter_id="runlens.attribution",
                    adapter_version="0.1.0",
                    confidence=conf,
                    evidence_refs=[p_seg.outcome_id, *(r.run_id for r in matched_ref_runs)],
                ),
            )
        )

        # Emit secondary plausible alternative attribution candidate when evidence is close.
        if len(signals) > 1 and signals[1].score >= top.score * 0.55:
            alt = signals[1]
            alt_conf = float(np.clip(conf * (alt.score / max(top.score, 1e-6)), 0.30, 0.85))
            attributions.append(
                PerformanceAttribution(
                    attribution_id=f"{player_run.run_id}_{seg.segment_id}_rank2",
                    target_run_id=player_run.run_id,
                    reference_run_ids=[r.run_id for r in matched_ref_runs],
                    comparability_key=comp_key,
                    segment_id=seg.segment_id,
                    rank=2,
                    support_label="plausible_alternative",
                    deficit_ms_low=low_ms,
                    deficit_ms_median=med_ms,
                    deficit_ms_high=high_ms,
                    onset_s_m=onset_s_m,
                    onset_offset_before_segment_m=onset_before_m,
                    primary_factor=alt.factor,
                    alternative_factors=[top.factor],
                    sample_size_refs=len(matched_ref_runs),
                    sample_size_player_history=len(hist_outs),
                    evidence_metrics=dict(alt.evidence_metrics),
                    explanation_summary=(
                        f"Plausible alternative ({alt.factor.value}, confidence {alt_conf:.2f}): "
                        f"{alt.summary_clause}"
                    ),
                    provenance=Provenance(
                        source=DataSource.INFERRED,
                        adapter_id="runlens.attribution",
                        adapter_version="0.1.0",
                        confidence=alt_conf,
                        evidence_refs=[p_seg.outcome_id],
                    ),
                )
            )

    # Sort primarily by segment median deficit descending, then by hypothesis rank ascending.
    attributions.sort(key=lambda a: (-a.deficit_ms_median, a.rank))
    return attributions
