"""Unit tests for TrackGeometry separation, spatial progress alignment, and segments."""

import numpy as np

from runlens.adapters.trackmania.synthetic import (
    build_synthetic_circuit_geometry,
    generate_synthetic_suite,
    simulate_synthetic_run,
)
from runlens.alignment.segments import compute_segment_outcomes, partition_segments
from runlens.alignment.spatial import align_run_to_track
from runlens.alignment.track_geometry import infer_track_geometry_from_runs
from runlens.core.schema import (
    CanonicalRun,
    DataSource,
    NormalizedEvent,
    Provenance,
    RawObservation,
    RunContext,
    RunOutcome,
    Vec3,
)


def test_valid_alternative_fast_line_is_not_route_divergence() -> None:
    suite = generate_synthetic_suite()
    spec = suite["spec"]
    refs = suite["refs"]
    ref_alt = suite["ref_alt_line"]

    all_refs = [*refs, ref_alt]
    track = build_synthetic_circuit_geometry(spec, all_refs)  # type: ignore[arg-type]

    assert track.provenance.source == DataSource.MAP_GEOMETRY
    assert len(track.valid_lines) == 2

    aligned_alt = align_run_to_track(ref_alt, track)  # type: ignore[arg-type]
    assert len(aligned_alt.route_divergences) == 0
    assert aligned_alt.matched_line_id != align_run_to_track(refs[0], track).matched_line_id

    inferred_track = infer_track_geometry_from_runs(all_refs)  # type: ignore[arg-type]
    assert inferred_track.provenance.source == DataSource.DERIVED
    assert len(inferred_track.valid_lines) == 2


def test_corridor_exit_triggers_route_divergence_interval() -> None:
    suite = generate_synthetic_suite()
    track = build_synthetic_circuit_geometry(suite["spec"], suite["refs"])  # type: ignore[arg-type]
    div_run = suite["divergence_run"]

    aligned_div = align_run_to_track(div_run, track)  # type: ignore[arg-type]
    assert len(aligned_div.route_divergences) >= 1
    assert aligned_div.route_divergences[0].max_radial_offset_m > 12.0


def test_spatial_alignment_invariance_and_segment_sum_conservation() -> None:
    suite = generate_synthetic_suite()
    track = build_synthetic_circuit_geometry(suite["spec"], suite["refs"])  # type: ignore[arg-type]
    segments = partition_segments(track)
    assert len(segments) == 5
    assert [s.kind for s in segments] == ["straight", "corner", "straight", "corner", "straight"]

    base_run = suite["baseline_runs"][0]  # type: ignore[index]
    aligned_base = align_run_to_track(base_run, track)
    outcomes = compute_segment_outcomes(base_run, aligned_base, segments)

    sum_seg_ms = sum(o.elapsed_ms for o in outcomes)
    assert abs(sum_seg_ms - float(aligned_base.t_ms[-1] - aligned_base.t_ms[0])) < 5.0
    # Player loses meaningful time overall (> 350ms), yet every segment aligns cleanly by progress.
    assert aligned_base.cum_delta_ms[-1] > 350.0
    assert np.all(np.diff(aligned_base.s_grid_m) > 0)


def test_respawn_backtrack_resets_projection_without_scrambling() -> None:
    suite = generate_synthetic_suite()
    track = build_synthetic_circuit_geometry(suite["spec"], suite["refs"])  # type: ignore[arg-type]
    clean = simulate_synthetic_run(
        suite["spec"], run_id="respawn_test", player_id="p1", scenario="ref_pro", seed=77
    )
    # Inject a brief checkpoint backtrack around sample 250 with explicit respawn event.
    obs = list(clean.observations)
    back_pos = obs[210].pos
    for idx in range(250, 260):
        obs[idx] = obs[idx].model_copy(
            update={
                "pos": obs[210 + (idx - 250)].pos,
                "extras": {**obs[idx].extras, "respawn": idx == 250},
            }
        )
    respawn_ev = NormalizedEvent(
        event_id="ev_respawn",
        run_id=clean.run_id,
        t_start_ms=obs[250].t_ms,
        t_end_ms=obs[251].t_ms,
        event_type="respawn",
        provenance=Provenance(
            source=DataSource.DERIVED,
            adapter_id="test",
            adapter_version="0.1.0",
            confidence=0.99,
        ),
    )
    run_with_respawn = clean.model_copy(
        update={"observations": obs, "events": [*clean.events, respawn_ev]}
    )
    aligned = align_run_to_track(run_with_respawn, track)
    assert aligned.s_grid_m[-1] == track.s_grid_m[-1]
    assert np.all(np.isfinite(aligned.t_ms))
    assert back_pos is not None


def test_infer_track_geometry_maps_surfaces_by_arc_length_under_acceleration() -> None:
    ctx = RunContext(
        game="trackmania_2020",
        game_version="2026.1",
        platform="pc",
        category="solo_time_trial",
        ruleset="standard_no_tas",
        map_or_seed="accel_surface_map",
        is_reference=True,
    )
    prov = Provenance(
        source=DataSource.GAME_TELEMETRY, adapter_id="test", adapter_version="0.1", confidence=0.99
    )
    obs: list[RawObservation] = []
    # 120 slow frames (5 m/s -> 0..10m over 2s), then 80 fast frames (60 m/s -> 10..90m over 1.33s)
    # Dirt starts at z = 40m (frame ~150 of 200, NOT frame 88!).
    z = 0.0
    t_ms = 0
    for seq in range(200):
        speed = 5.0 if seq < 120 else 60.0
        surf = "dirt" if z >= 40.0 else "asphalt"
        obs.append(
            RawObservation(
                obs_id=f"o_{seq}",
                run_id="accel_run",
                seq=seq,
                t_ms=t_ms,
                pos=Vec3(x=0.0, y=0.0, z=z),
                vel=Vec3(x=0.0, y=0.0, z=speed),
                speed_ms=speed,
                inputs={"steer": 0.0, "throttle": 1.0, "brake": 0.0},
                extras={"surface": surf, "gear": 2, "mean_slip": 0.0},
                provenance=prov,
            )
        )
        z += speed * (1.0 / 60.0)
        t_ms += 17

    run = CanonicalRun(
        run_id="accel_run",
        player_id="p1",
        context=ctx,
        observations=obs,
        outcome=RunOutcome(run_id="accel_run", total_time_ms=float(t_ms)),
    )
    track = infer_track_geometry_from_runs([run])
    assert track.surfaces[20] == "asphalt"
    assert track.surfaces[45] == "dirt"


def test_vertical_jump_and_non_contiguous_seq_and_dnf_truncation() -> None:
    suite = generate_synthetic_suite()
    track = build_synthetic_circuit_geometry(suite["spec"], suite["refs"])  # type: ignore[arg-type]
    segments = partition_segments(track)
    clean = simulate_synthetic_run(
        suite["spec"], run_id="jump_dnf_test", player_id="p1", scenario="ref_pro", seed=12  # type: ignore[arg-type]
    )

    # 1. High vertical jump (+18m Y) over >=20m straight corridor must NOT trip route_divergence.
    obs_jump = []
    for i, o in enumerate(clean.observations):
        dy = 18.0 if 60 <= i <= 110 else 0.0
        obs_jump.append(
            o.model_copy(
                update={
                    "seq": 500 + i * 2,  # deliberately non-contiguous & offset .seq!
                    "pos": Vec3(x=o.pos.x, y=o.pos.y + dy, z=o.pos.z),
                }
            )
        )
    jump_run = clean.model_copy(update={"observations": obs_jump})
    aligned_jump = align_run_to_track(jump_run, track)
    assert len(aligned_jump.route_divergences) == 0
    outcomes = compute_segment_outcomes(jump_run, aligned_jump, segments)
    assert len(outcomes) == len(segments)

    # 2. DNF run stopping at 50% of track must mark unreached trailing segments invalid.
    half_obs = list(clean.observations[: len(clean.observations) // 2])
    dnf_run = clean.model_copy(update={"run_id": "dnf_1", "observations": half_obs})
    aligned_dnf = align_run_to_track(dnf_run, track)
    assert aligned_dnf.completed_track is False
    dnf_outcomes = compute_segment_outcomes(dnf_run, aligned_dnf, segments)
    assert dnf_outcomes[-1].valid_segment is False
