"""Unit tests for empirical noise bounds and closed-loop hypothesis verdicts."""

from runlens.adapters.trackmania.synthetic import (
    build_synthetic_circuit_geometry,
    generate_synthetic_suite,
)
from runlens.alignment.segments import compute_segment_outcomes, partition_segments
from runlens.alignment.spatial import align_run_to_track
from runlens.attribution.engine import attribute_performance_gaps
from runlens.core.schema import (
    BehaviorPredicate,
    CoachingHypothesis,
    DataSource,
    HypothesisStatus,
    Provenance,
)
from runlens.hypothesis.loop import (
    compute_empirical_noise_threshold,
    evaluate_hypothesis,
    generate_hypotheses,
)


def _outcomes_for(runs, track, segments):
    all_outs = []
    for r in runs:
        aligned = align_run_to_track(r, track)
        all_outs.extend(compute_segment_outcomes(r, aligned, segments))
    return all_outs


def test_empirical_noise_threshold_rejects_trivial_subnoise_fluctuation() -> None:
    baseline_times = [2400.0, 2460.0, 2345.0, 2495.0]
    req, noise_95, min_pract, source = compute_empirical_noise_threshold(
        baseline_times, 2425.0, n_followup=2
    )
    assert source == "empirical_baseline_t95"
    assert noise_95 > 40.0
    assert req == max(noise_95, min_pract)

    # Small-sample fallback still forbids tiny 3ms noise thresholds.
    req_small, noise_small, _, src_small = compute_empirical_noise_threshold([2400.0], 2400.0)
    assert src_small == "small_sample_fallback"
    assert noise_small >= 40.0
    assert req_small >= 40.0


def test_closed_loop_supported_not_executed_refuted_and_inconclusive() -> None:
    suite = generate_synthetic_suite()
    refs = suite["refs"]
    base_runs = suite["baseline_runs"]
    complied_runs = suite["complied_runs"]
    not_exec_runs = suite["not_exec_runs"]
    refuted_runs = suite["refuted_runs"]

    track = build_synthetic_circuit_geometry(suite["spec"], refs)  # type: ignore[arg-type]
    segments = partition_segments(track)

    ref_aligned = [align_run_to_track(r, track) for r in refs]  # type: ignore[arg-type]
    target = base_runs[-1]  # type: ignore[index]
    target_aligned = align_run_to_track(target, track)

    attrs = attribute_performance_gaps(
        player_run=target,
        player_aligned=target_aligned,
        track=track,
        ref_runs=refs,  # type: ignore[arg-type]
        ref_aligned_list=ref_aligned,
        segments=segments,
    )
    hyps = generate_hypotheses(
        attributions=attrs,
        player_run=target,
        player_aligned=target_aligned,
        ref_runs=refs,  # type: ignore[arg-type]
        ref_aligned_list=ref_aligned,
        segments=segments,
    )
    t1_hyp = next(h for h in hyps if h.segment_id == "seg_02_corner_left")

    base_outs = _outcomes_for(base_runs, track, segments)
    complied_outs = _outcomes_for(complied_runs, track, segments)
    not_exec_outs = _outcomes_for(not_exec_runs, track, segments)

    # 1. SUPPORTED when behavior changes AND empirical threshold exceeded.
    supported = evaluate_hypothesis(t1_hyp, base_outs, complied_outs)
    assert supported.status == HypothesisStatus.SUPPORTED
    assert float(supported.evaluation_summary["observed_effect_ms"]) > float(
        supported.evaluation_summary["required_threshold_ms"]
    )

    # 2. NOT_EXECUTED when player fails to satisfy BehaviorPredicate.
    not_exec = evaluate_hypothesis(t1_hyp, base_outs, not_exec_outs)
    assert not_exec.status == HypothesisStatus.NOT_EXECUTED
    assert int(not_exec.evaluation_summary["adhered_runs"]) == 0

    # 3. INCONCLUSIVE when player complies but gain (e.g. 5ms) is below noise threshold.
    base_med_ms = float(supported.evaluation_summary["baseline_median_ms"])
    marginal_outs = [
        o.model_copy(update={"elapsed_ms": base_med_ms - 5.0})
        if o.segment_id == t1_hyp.segment_id
        else o
        for o in complied_outs
    ]
    inconclusive = evaluate_hypothesis(t1_hyp, base_outs, marginal_outs)
    assert inconclusive.status == HypothesisStatus.INCONCLUSIVE

    # 4. REFUTED when player forces Turn 2 extreme inside line cleanly yet loses time.
    refuted_outs = _outcomes_for(refuted_runs, track, segments)
    t2_hyp = CoachingHypothesis(
        hypothesis_id="hyp_t2_inside_test",
        comparability_key=t1_hyp.comparability_key,
        segment_id="seg_04_corner_right",
        attribution_id="att_t2",
        statement="Test forcing deep inside apex on seg_04_corner_right.",
        expected_gain_ms_low=40.0,
        expected_gain_ms_high=120.0,
        target_predicates=[
            BehaviorPredicate(
                metric_key="apex_abs_lateral_offset_m",
                operator="ge",
                target_low=2.5,
                baseline_value=0.3,
                unit="m",
            )
        ],
        recommended_drill="Force inside line on seg_04_corner_right.",
        baseline_run_ids=[r.run_id for r in base_runs],  # type: ignore[union-attr]
        provenance=Provenance(
            source=DataSource.INFERRED,
            adapter_id="test",
            adapter_version="0.1.0",
            confidence=0.75,
        ),
    )
    refuted = evaluate_hypothesis(t2_hyp, base_outs, refuted_outs)
    assert refuted.status == HypothesisStatus.REFUTED
    assert int(refuted.evaluation_summary["adhered_runs"]) == 3
    assert float(refuted.evaluation_summary["observed_effect_ms"]) <= 0.0


def test_evaluate_hypothesis_rejects_supported_when_exit_speed_collapses() -> None:
    suite = generate_synthetic_suite()
    refs = suite["refs"]
    base_runs = suite["baseline_runs"]
    complied_runs = suite["complied_runs"]
    track = build_synthetic_circuit_geometry(suite["spec"], refs)  # type: ignore[arg-type]
    segments = partition_segments(track)
    ref_aligned = [align_run_to_track(r, track) for r in refs]  # type: ignore[arg-type]
    target = base_runs[-1]  # type: ignore[index]
    target_aligned = align_run_to_track(target, track)

    attrs = attribute_performance_gaps(
        player_run=target,
        player_aligned=target_aligned,
        track=track,
        ref_runs=refs,  # type: ignore[arg-type]
        ref_aligned_list=ref_aligned,
        segments=segments,
    )
    hyps = generate_hypotheses(
        attributions=attrs,
        player_run=target,
        player_aligned=target_aligned,
        ref_runs=refs,  # type: ignore[arg-type]
        ref_aligned_list=ref_aligned,
        segments=segments,
    )
    # Build a line hypothesis whose predicate lacks exit_speed_kmh.
    line_hyp = hyps[0].model_copy(
        update={
            "target_predicates": [
                BehaviorPredicate(
                    metric_key="apex_abs_lateral_offset_m",
                    operator="le",
                    target_low=5.0,
                    baseline_value=2.0,
                    unit="m",
                )
            ]
        }
    )
    base_outs = _outcomes_for(base_runs, track, segments)
    complied_outs = _outcomes_for(complied_runs, track, segments)
    # Corrupt exit speed on adhered followups despite big elapsed_ms improvement.
    pinched_outs = [
        o.model_copy(update={"exit_speed_kmh": max(10.0, o.exit_speed_kmh - 45.0)})
        if o.segment_id == line_hyp.segment_id
        else o
        for o in complied_outs
    ]
    verdict = evaluate_hypothesis(line_hyp, base_outs, pinched_outs)
    assert verdict.status != HypothesisStatus.SUPPORTED
    assert verdict.evaluation_summary["exit_speed_preserved"] is False


def test_delta_le_predicate_and_non_braking_hypothesis_generation() -> None:
    delta_pred = BehaviorPredicate(
        metric_key="brake_overlap_ms",
        operator="delta_le",
        target_low=-50.0,
        baseline_value=300.0,
        unit="ms",
    )
    assert delta_pred.is_satisfied(240.0)
    assert not delta_pred.is_satisfied(270.0)

    suite = generate_synthetic_suite()
    refs = suite["refs"]
    base_runs = suite["baseline_runs"]
    track = build_synthetic_circuit_geometry(suite["spec"], refs)  # type: ignore[arg-type]
    segments = partition_segments(track)
    ref_aligned = [align_run_to_track(r, track) for r in refs]  # type: ignore[arg-type]
    target = base_runs[-1]  # type: ignore[index]
    target_aligned = align_run_to_track(target, track)

    attrs = attribute_performance_gaps(
        player_run=target,
        player_aligned=target_aligned,
        track=track,
        ref_runs=refs,  # type: ignore[arg-type]
        ref_aligned_list=ref_aligned,
        segments=segments,
    )
    from runlens.core.schema import AttributionFactor

    base_attr = attrs[0]
    for factor in (
        AttributionFactor.LINE_GEOMETRY,
        AttributionFactor.THROTTLE_DEFICIT,
        AttributionFactor.STEERING_SLIP_INSTABILITY,
    ):
        synth_attr = base_attr.model_copy(update={"primary_factor": factor, "rank": 1})
        out_hyps = generate_hypotheses(
            attributions=[synth_attr],
            player_run=target,
            player_aligned=target_aligned,
            ref_runs=refs,  # type: ignore[arg-type]
            ref_aligned_list=ref_aligned,
            segments=segments,
        )
        assert len(out_hyps) == 1
        assert len(out_hyps[0].target_predicates) >= 1
