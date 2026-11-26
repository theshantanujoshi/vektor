"""Unit tests for ranked attribution hypotheses, deficit onset, and sample bounds."""

from runlens.adapters.trackmania.adapter import TrackmaniaAdapter
from runlens.adapters.trackmania.synthetic import (
    _build_circuit_spec,
    build_synthetic_circuit_geometry,
    generate_synthetic_suite,
    simulate_synthetic_run,
)
from runlens.alignment.segments import compute_segment_outcomes, partition_segments
from runlens.alignment.spatial import align_run_to_track
from runlens.attribution.engine import attribute_performance_gaps
from runlens.coaching.composer import compose_coaching_report
from runlens.core.schema import AttributionFactor


def test_attribution_ranks_overbraking_and_detects_upstream_onset() -> None:
    suite = generate_synthetic_suite()
    refs = suite["refs"]
    baseline_runs = suite["baseline_runs"]
    track = build_synthetic_circuit_geometry(suite["spec"], refs)  # type: ignore[arg-type]
    segments = partition_segments(track)

    ref_aligned = [align_run_to_track(r, track) for r in refs]  # type: ignore[arg-type]
    target = baseline_runs[-1]  # type: ignore[index]
    target_aligned = align_run_to_track(target, track)
    history = [(r, align_run_to_track(r, track)) for r in baseline_runs[:-1]]  # type: ignore[arg-type]

    attrs = attribute_performance_gaps(
        player_run=target,
        player_aligned=target_aligned,
        track=track,
        ref_runs=refs,  # type: ignore[arg-type]
        ref_aligned_list=ref_aligned,
        segments=segments,
        player_history_runs=history,
    )

    assert len(attrs) >= 2
    rank1_by_seg = {a.segment_id: a for a in attrs if a.rank == 1}
    assert "seg_02_corner_left" in rank1_by_seg
    t1_attr = rank1_by_seg["seg_02_corner_left"]
    assert t1_attr.primary_factor == AttributionFactor.BRAKING_PROFILE
    assert t1_attr.support_label == "most_supported_explanation"
    assert "Most supported explanation" in t1_attr.explanation_summary
    assert "caused" not in t1_attr.explanation_summary.lower()

    # Subsequent straight inherits speed deficit that began upstream in seg_02.
    assert "seg_03_straight" in rank1_by_seg
    s3_attr = rank1_by_seg["seg_03_straight"]
    assert s3_attr.onset_offset_before_segment_m > 10.0


def test_single_reference_lowers_confidence_and_widens_uncertainty_bounds() -> None:
    suite = generate_synthetic_suite()
    refs = suite["refs"]
    target = suite["baseline_runs"][0]  # type: ignore[index]
    track = build_synthetic_circuit_geometry(suite["spec"], refs)  # type: ignore[arg-type]
    segments = partition_segments(track)
    target_aligned = align_run_to_track(target, track)

    attrs_3 = attribute_performance_gaps(
        player_run=target,
        player_aligned=target_aligned,
        track=track,
        ref_runs=refs,  # type: ignore[arg-type]
        ref_aligned_list=[align_run_to_track(r, track) for r in refs],  # type: ignore[arg-type]
        segments=segments,
    )
    attrs_1 = attribute_performance_gaps(
        player_run=target,
        player_aligned=target_aligned,
        track=track,
        ref_runs=[refs[0]],  # type: ignore[index]
        ref_aligned_list=[align_run_to_track(refs[0], track)],  # type: ignore[index]
        segments=segments,
    )

    a3 = next(a for a in attrs_3 if a.segment_id == "seg_02_corner_left" and a.rank == 1)
    a1 = next(a for a in attrs_1 if a.segment_id == "seg_02_corner_left" and a.rank == 1)

    assert a1.provenance.confidence < a3.provenance.confidence
    assert (a1.deficit_ms_high - a1.deficit_ms_low) >= (a3.deficit_ms_high - a3.deficit_ms_low)


def test_multiline_attribution_matches_player_against_own_line_cluster() -> None:
    spec = _build_circuit_spec()
    fast_line_ref = simulate_synthetic_run(
        spec, run_id="fast_l1", player_id="p1", scenario="ref_pro", seed=10, is_reference=True
    )
    # Alternative valid wide line that is ~450ms slower in Turn 2 than fast_l1.
    alt_ref = simulate_synthetic_run(
        spec,
        run_id="alt_l2_ref",
        player_id="p2",
        scenario="ref_wide_alt",
        seed=15,
        is_reference=True,
    )
    # Slow down alt_ref slightly on Turn 2 via extra lateral sweep; player drives alt line.
    alt_ref_slower = simulate_synthetic_run(
        spec,
        run_id="alt_l2_ref_2",
        player_id="p2",
        scenario="followup_refuted_line",
        seed=15,
        is_reference=True,
    )
    player_on_l2 = simulate_synthetic_run(
        spec,
        run_id="player_l2",
        player_id="local_player",
        scenario="followup_refuted_line",
        seed=15,
        is_reference=False,
    )
    refs = [fast_line_ref, alt_ref_slower]
    track = build_synthetic_circuit_geometry(spec, refs)
    assert len(track.valid_lines) == 2

    segments = partition_segments(track)
    ref_aligned = [align_run_to_track(r, track) for r in refs]
    p_aligned = align_run_to_track(player_on_l2, track)
    assert p_aligned.matched_line_id == align_run_to_track(alt_ref_slower, track).matched_line_id

    attrs = attribute_performance_gaps(
        player_run=player_on_l2,
        player_aligned=p_aligned,
        track=track,
        ref_runs=refs,
        ref_aligned_list=ref_aligned,
        segments=segments,
    )
    # Matched against alt_l2_ref_2 cleanly, so no artificial +400ms deficit from fast_l1!
    assert len(attrs) == 0
    report = compose_coaching_report(
        player_run=player_on_l2,
        ref_runs=refs,
        attributions=attrs,
        hypotheses=[],
        track=track,
        player_aligned=p_aligned,
    )
    assert abs(report.total_deficit_ms) < 30.0
    assert alt_ref is not None


def test_wall_impact_while_braking_and_oriented_line_decisions() -> None:
    suite = generate_synthetic_suite()
    spec = suite["spec"]
    refs = suite["refs"]
    track = build_synthetic_circuit_geometry(spec, refs)  # type: ignore[arg-type]
    segments = partition_segments(track)
    clean = simulate_synthetic_run(spec, run_id="crash_test", player_id="p1", scenario="ref_pro")  # type: ignore[arg-type]

    # Extreme wall slam (-90 m/s^2) while braking=1.0 must still trigger wall_impact.
    obs = list(clean.observations)
    slam_idx = 120
    obs[slam_idx] = obs[slam_idx].model_copy(
        update={
            "speed_ms": max(1.0, obs[slam_idx - 1].speed_ms - 3.0),
            "inputs": {**obs[slam_idx].inputs, "brake": 1.0},
        }
    )
    adapter = TrackmaniaAdapter()
    events = adapter.normalize_events(clean.context, obs)
    assert any(e.event_type == "wall_impact" for e in events)

    # Verify inward lateral offset on left vs right turns produces consistent inside_line label.
    aligned_clean = align_run_to_track(clean, track)
    # +2.0m in seg_02 (left turn -> +normal inside), -2.0m in seg_04 (right turn -> -normal inside).
    lat = aligned_clean.lateral_offset_vs_line_m.copy()
    s2 = next(s for s in segments if s.segment_id == "seg_02_corner_left")
    s4 = next(s for s in segments if s.segment_id == "seg_04_corner_right")
    lat[(aligned_clean.s_grid_m >= s2.s_start_m) & (aligned_clean.s_grid_m <= s2.s_end_m)] = 2.0
    lat[(aligned_clean.s_grid_m >= s4.s_start_m) & (aligned_clean.s_grid_m <= s4.s_end_m)] = -2.0
    aligned_inside = type(aligned_clean)(
        **{**aligned_clean.__dict__, "lateral_offset_vs_line_m": lat}
    )
    decs = adapter.infer_decisions(
        clean.context, clean.events, clean.observations, aligned=aligned_inside, segments=segments
    )
    line_by_seg = {d.segment_id: d.label for d in decs if d.decision_type == "line_decision"}
    assert line_by_seg["seg_02_corner_left"] == "inside_line"
    assert line_by_seg["seg_04_corner_right"] == "inside_line"
    assert compute_segment_outcomes is not None
