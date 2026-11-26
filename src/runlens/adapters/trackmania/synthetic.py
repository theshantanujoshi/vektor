"""Physics-consistent 60Hz synthetic Trackmania circuit and behavior scenario suite."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from runlens.adapters.trackmania.adapter import TrackmaniaAdapter
from runlens.alignment.track_geometry import TrackGeometry, build_track_geometry_from_centerline
from runlens.core.schema import (
    CanonicalRun,
    DataSource,
    Provenance,
    RawObservation,
    RunContext,
    RunOutcome,
    Vec3,
)


@dataclass(frozen=True)
class SyntheticCircuitSpec:
    """Analytical multi-corner circuit used for deterministic M1-A verification."""

    map_uid: str
    map_name: str
    centerline_xyz: np.ndarray
    s_dense: np.ndarray
    curvature_dense: np.ndarray
    corridor_half_width_m: float
    surfaces: list[str]


def _build_circuit_spec(
    map_uid: str = "tm_synth_circuit_01",
    map_name: str = "Synthetic Proving Circuit",
) -> SyntheticCircuitSpec:
    """Build a C1-smooth ~855m circuit with left hairpin and right sweeper."""
    # Piecewise curvature profile sampled every 0.5m along arc length.
    # Seg 1: 0..220m straight (k=0)
    # Seg 2: 220..324m left hairpin 135 deg, R=44m (k=+0.0227)
    # Seg 3: 324..534m straight (k=0)
    # Seg 4: 534..634m right sweeper 110 deg, R=52m (k=-0.0192)
    # Seg 5: 634..854m finish straight (k=0)
    ds = 0.5
    total_len = 854.0
    s_dense = np.arange(0.0, total_len + 1e-6, ds, dtype=np.float64)
    kappa = np.zeros_like(s_dense)

    def _smooth_bump(
        s_arr: np.ndarray, a: float, b: float, peak: float, ramp: float = 10.0
    ) -> np.ndarray:
        out = np.zeros_like(s_arr)
        for i, s in enumerate(s_arr):
            if a <= s <= b:
                if s < a + ramp:
                    out[i] = peak * 0.5 * (1.0 - np.cos(np.pi * (s - a) / ramp))
                elif s > b - ramp:
                    out[i] = peak * 0.5 * (1.0 - np.cos(np.pi * (b - s) / ramp))
                else:
                    out[i] = peak
        return out

    kappa += _smooth_bump(s_dense, 220.0, 324.0, +0.024)
    kappa += _smooth_bump(s_dense, 534.0, 634.0, -0.021)

    theta = np.cumsum(kappa) * ds
    x = np.cumsum(np.sin(theta) * ds)
    z = np.cumsum(np.cos(theta) * ds)
    y = 2.0 * np.sin(2.0 * np.pi * s_dense / total_len)
    centerline = np.column_stack([x, y, z])

    surfaces = ["dirt" if 525.0 <= s <= 645.0 else "asphalt" for s in s_dense]
    return SyntheticCircuitSpec(
        map_uid=map_uid,
        map_name=map_name,
        centerline_xyz=centerline,
        s_dense=s_dense,
        curvature_dense=kappa,
        corridor_half_width_m=9.0,
        surfaces=surfaces,
    )


def _circuit_context(
    spec: SyntheticCircuitSpec,
    *,
    is_reference: bool,
) -> RunContext:
    return RunContext(
        game="trackmania_2020",
        game_version="2026.1",
        platform="pc_windows",
        category="solo_time_trial",
        ruleset="standard_no_tas",
        map_or_seed=spec.map_uid,
        map_name=spec.map_name,
        mod_state="synthetic_telemetry",
        patch="2026-01",
        timing_method="igt_race_ms",
        is_reference=is_reference,
    )


def _eval_centerline(
    spec: SyntheticCircuitSpec, s: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray, float, str]:
    s_clamped = float(np.clip(s, 0.0, spec.s_dense[-1]))
    pos = np.array(
        [np.interp(s_clamped, spec.s_dense, spec.centerline_xyz[:, d]) for d in range(3)],
        dtype=np.float64,
    )
    # Forward tangent via finite difference.
    s_next = min(float(spec.s_dense[-1]), s_clamped + 0.5)
    s_prev = max(0.0, s_clamped - 0.5)
    p_next = np.array(
        [np.interp(s_next, spec.s_dense, spec.centerline_xyz[:, d]) for d in range(3)]
    )
    p_prev = np.array(
        [np.interp(s_prev, spec.s_dense, spec.centerline_xyz[:, d]) for d in range(3)]
    )
    tang = p_next - p_prev
    tang /= max(1e-8, float(np.linalg.norm(tang)))
    xz_t = np.array([tang[0], 0.0, tang[2]])
    xz_t /= max(1e-8, float(np.linalg.norm(xz_t)))
    normal = np.cross(np.array([0.0, 1.0, 0.0]), xz_t)
    normal /= max(1e-8, float(np.linalg.norm(normal)))
    kappa = float(np.interp(s_clamped, spec.s_dense, spec.curvature_dense))
    surf_idx = int(np.clip(round(s_clamped / 0.5), 0, len(spec.surfaces) - 1))
    return pos, tang, normal, kappa, spec.surfaces[surf_idx]


def simulate_synthetic_run(
    spec: SyntheticCircuitSpec,
    *,
    run_id: str,
    player_id: str,
    scenario: str,
    seed: int = 0,
    is_reference: bool = False,
) -> CanonicalRun:
    """Integrate a physically self-consistent 60Hz Trackmania run for a named scenario."""
    rng = np.random.default_rng(seed)
    dt = 1.0 / 60.0
    total_s = float(spec.s_dense[-1])

    # Scenario parameters governing deterministic physical choices + tiny organic jitter.
    turn1_brake_start = 205.0 + float(rng.normal(0.0, 0.7))
    turn1_brake_end = 236.0 + float(rng.normal(0.0, 0.6))
    turn1_apex_lat = -1.5
    turn2_apex_lat = 1.4
    turn2_wide_penalty = 0.0
    throttle_scale = 1.0
    route_cut_t4 = False

    if scenario == "ref_pro":
        turn1_brake_end = 234.0 + float(rng.normal(0.0, 0.4))
    elif scenario == "ref_wide_alt":
        # Alternative valid fast line in Turn 2 (wider sweep inside 9m corridor).
        turn1_apex_lat = 1.6
        turn2_apex_lat = -4.2
        turn1_brake_end = 235.0
    elif scenario == "baseline_overbrake":
        # Drag brakes deep into Turn 1 steering, hurting Turn 1 + Turn 1->2 straight.
        turn1_brake_start = 212.0 + float(rng.normal(0.0, 0.8))
        turn1_brake_end = 264.0 + float(rng.normal(0.0, 1.0))
        turn1_apex_lat = -1.3 + float(rng.normal(0.0, 0.15))
    elif scenario == "followup_complied":
        # Player fixes braking overlap cleanly in Turn 1 (complies with BehaviorPredicate).
        turn1_brake_start = 206.0 + float(rng.normal(0.0, 0.7))
        turn1_brake_end = 236.0 + float(rng.normal(0.0, 0.7))
    elif scenario == "followup_not_executed":
        # Player runs again without fixing braking overlap.
        turn1_brake_start = 213.0 + float(rng.normal(0.0, 0.8))
        turn1_brake_end = 266.0 + float(rng.normal(0.0, 1.0))
    elif scenario == "followup_refuted_line":
        # Player forces tight inside line in Turn 2 (hits predicate) that scrubs speed.
        turn2_apex_lat = 6.2
        turn2_wide_penalty = 1.45
    elif scenario == "route_divergence":
        route_cut_t4 = True
    else:
        raise ValueError(f"Unknown synthetic scenario: {scenario}")

    ctx = _circuit_context(spec, is_reference=is_reference)
    prov = Provenance(
        source=DataSource.GAME_TELEMETRY,
        adapter_id="trackmania_2020_synthetic",
        adapter_version="0.1.0",
        confidence=0.99,
    )

    s = 0.0
    speed = 18.0  # rolling start at 65 km/h
    t_s = 0.0
    seq = 0
    prev_lat = 0.0
    observations: list[RawObservation] = []

    while s < total_s and seq < 3600:
        center, tang, normal, kappa, surface = _eval_centerline(spec, s)

        # Lateral target smoothly bends toward corner apex inside Turn 1 and Turn 2.
        lat_target = 0.0
        if 200.0 <= s <= 345.0:
            w = float(np.sin(np.pi * (s - 200.0) / 145.0))
            lat_target = turn1_apex_lat * (w**1.3)
        elif 515.0 <= s <= 655.0:
            w = float(np.sin(np.pi * (s - 515.0) / 140.0))
            lat_target = turn2_apex_lat * (w**1.3)
        if route_cut_t4 and 520.0 <= s <= 650.0:
            w = float(np.sin(np.pi * (s - 520.0) / 130.0))
            lat_target = 16.5 * w  # well outside 9.0m corridor half-width!

        lat = prev_lat + (lat_target - prev_lat) * 0.25
        prev_lat = lat

        # Inputs & physics: braking, cornering scrub, acceleration.
        braking = 0.0
        throttle = 1.0 * throttle_scale
        if (turn1_brake_start <= s <= turn1_brake_end) or (515.0 <= s <= 548.0 and speed > 52.0):
            braking = 1.0
            throttle = 0.0

        steer = float(np.clip(kappa * 32.0 + float(rng.normal(0.0, 0.01)), -1.0, 1.0))

        # Longitudinal dynamics (m/s^2).
        accel = 13.5 * throttle - 26.0 * braking - 0.0014 * (speed**2)
        if surface == "dirt":
            accel -= 1.2
        lateral_load = abs(kappa) * (speed**2)
        grip_scrub = max(0.0, lateral_load - 42.0) * 0.22
        if turn2_wide_penalty > 0.0 and 534.0 <= s <= 634.0:
            grip_scrub += 3.5 * turn2_wide_penalty

        speed = float(np.clip(speed + (accel - grip_scrub) * dt, 12.0, 82.0))
        gear = int(np.clip(1 + int(speed // 15.0), 1, 5))
        slip = float(np.clip(abs(steer) * 0.22 + (0.14 if surface == "dirt" else 0.02), 0.0, 0.9))

        pos = center + normal * lat
        vel = tang * speed

        observations.append(
            RawObservation(
                obs_id=f"{run_id}_obs_{seq:05d}",
                run_id=run_id,
                seq=seq,
                t_ms=int(round(t_s * 1000.0)),
                pos=Vec3(x=float(pos[0]), y=float(pos[1]), z=float(pos[2])),
                vel=Vec3(x=float(vel[0]), y=float(vel[1]), z=float(vel[2])),
                speed_ms=speed,
                heading=Vec3(x=float(tang[0]), y=float(tang[1]), z=float(tang[2])),
                up=Vec3(x=0.0, y=1.0, z=0.0),
                inputs={"steer": steer, "throttle": float(throttle), "brake": float(braking)},
                extras={
                    "gear": gear,
                    "mean_slip": slip,
                    "surface": surface,
                    "ground_contact": True,
                },
                provenance=prov,
            )
        )

        # Advance arc length accounting for path angle vs centerline.
        ds_step = speed * dt / max(1.0, 1.0 - kappa * lat)
        s += max(0.1, ds_step)
        t_s += dt
        seq += 1

    adapter = TrackmaniaAdapter()
    events = adapter.normalize_events(ctx, observations)
    total_ms = float(observations[-1].t_ms)
    return CanonicalRun(
        run_id=run_id,
        player_id=player_id,
        context=ctx,
        observations=observations,
        events=events,
        decisions=[],
        outcome=RunOutcome(
            run_id=run_id,
            total_time_ms=total_ms,
            completed=True,
            respawn_count=0,
            valid_run=True,
            segment_outcomes=[],
        ),
    )


def build_synthetic_circuit_geometry(
    spec: SyntheticCircuitSpec,
    reference_runs: list[CanonicalRun],
) -> TrackGeometry:
    """Build true TrackGeometry from circuit spec + valid reference line clusters."""
    return build_track_geometry_from_centerline(
        map_or_seed=spec.map_uid,
        comparability_key=reference_runs[0].context.comparability_key(),
        centerline_points_xyz=spec.centerline_xyz,
        corridor_half_width_m=spec.corridor_half_width_m,
        reference_runs=reference_runs,
        surfaces=spec.surfaces,
        grid_step_m=1.0,
        line_cluster_threshold_m=2.0,
    )


def generate_synthetic_suite() -> dict[str, object]:
    """Generate complete deterministic M1-A dataset for tests and `runlens demo`."""
    spec = _build_circuit_spec()
    refs = [
        simulate_synthetic_run(
            spec,
            run_id=f"ref_pro_{i}",
            player_id=f"pro_{i}",
            scenario="ref_pro",
            seed=100 + i,
            is_reference=True,
        )
        for i in range(1, 4)
    ]
    ref_alt_line = simulate_synthetic_run(
        spec,
        run_id="ref_wide_alt",
        player_id="pro_alt",
        scenario="ref_wide_alt",
        seed=150,
        is_reference=True,
    )
    baseline_runs = [
        simulate_synthetic_run(
            spec,
            run_id=f"player_base_{i}",
            player_id="local_player",
            scenario="baseline_overbrake",
            seed=200 + i,
        )
        for i in range(1, 5)
    ]
    complied_runs = [
        simulate_synthetic_run(
            spec,
            run_id=f"player_complied_{i}",
            player_id="local_player",
            scenario="followup_complied",
            seed=300 + i,
        )
        for i in range(1, 4)
    ]
    not_exec_runs = [
        simulate_synthetic_run(
            spec,
            run_id=f"player_not_exec_{i}",
            player_id="local_player",
            scenario="followup_not_executed",
            seed=400 + i,
        )
        for i in range(1, 3)
    ]
    refuted_runs = [
        simulate_synthetic_run(
            spec,
            run_id=f"player_refuted_{i}",
            player_id="local_player",
            scenario="followup_refuted_line",
            seed=500 + i,
        )
        for i in range(1, 4)
    ]
    divergence_run = simulate_synthetic_run(
        spec,
        run_id="player_route_div",
        player_id="local_player",
        scenario="route_divergence",
        seed=600,
    )

    return {
        "spec": spec,
        "refs": refs,
        "ref_alt_line": ref_alt_line,
        "baseline_runs": baseline_runs,
        "complied_runs": complied_runs,
        "not_exec_runs": not_exec_runs,
        "refuted_runs": refuted_runs,
        "divergence_run": divergence_run,
    }
