"""Unit tests for M2-C overlay prefs, brief compiler, and deterministic HUD mirror."""

from __future__ import annotations

from pathlib import Path

import pytest

from vektor.adapters.trackmania.synthetic import generate_synthetic_suite
from vektor.core.schema import HypothesisStatus
from vektor.overlay import (
    OverlayNoReferencesError,
    OverlayNotFoundError,
    OverlayPrefsStore,
    OverlayStateMachine,
    OverlayValidationError,
    compile_overlay_brief,
    simulate_overlay_on_run,
)
from vektor.pipeline import analyze_run_against_references
from vektor.storage.store import LocalRunStore


def _make_run_with_prestart(run):
    """Prepend a negative race-clock observation simulating the 3-2-1 countdown."""
    first = run.observations[0]
    pre0 = first.model_copy(
        update={"obs_id": f"{run.run_id}_pre0", "seq": -2, "t_ms": -1200, "speed_ms": 0.0}
    )
    pre1 = first.model_copy(
        update={"obs_id": f"{run.run_id}_pre1", "seq": -1, "t_ms": -400, "speed_ms": 0.0}
    )
    shifted = [pre0, pre1]
    for i, ob in enumerate(run.observations):
        shifted.append(ob.model_copy(update={"seq": i}))
    return run.model_copy(update={"observations": shifted})


def test_overlay_prefs_isolated_from_sqlite_dbs(tmp_path: Path) -> None:
    base_dir = tmp_path / "vektor_home"
    prefs_store = OverlayPrefsStore(base_dir)

    initial = prefs_store.load()
    assert initial.lookahead_m == 120.0
    assert initial.flash_duration_s == 2.5
    assert initial.respawn_deviation_m == 25.0
    assert initial.pinned_by_map == {}

    updated = prefs_store.pin_map(
        "tm_synth_circuit_01",
        comparability_key="ck_demo",
        hypothesis_id="hyp_demo_1",
    )
    assert updated.pinned_by_map["tm_synth_circuit_01"].hypothesis_id == "hyp_demo_1"
    assert (base_dir / "overlay_prefs.json").is_file()
    assert not (base_dir / "vektor.db").exists()
    assert not (base_dir / "watcher.db").exists()

    cleared = prefs_store.clear_pin("tm_synth_circuit_01")
    assert cleared.pinned_by_map == {}


def test_brief_compiler_isolation_pinning_and_read_only_semantics(tmp_path: Path) -> None:
    store = LocalRunStore(tmp_path / "store")
    prefs = OverlayPrefsStore(store.base_dir)
    suite = generate_synthetic_suite()
    refs = suite["refs"]
    base_run = suite["baseline_runs"][-1]
    for run in [*refs, base_run]:
        store.save_run(run)

    # Same map_uid under a different ruleset ("tas") must never bleed into "standard_no_tas".
    tas_run = refs[0].model_copy(
        update={
            "run_id": "tas_ref_1",
            "context": refs[0].context.model_copy(
                update={"ruleset": "tas", "is_reference": True}
            ),
        }
    )
    store.save_run(tas_run)
    # Pin TAS context for the same map_uid and verify standard_no_tas ignores the cross-ruleset pin.
    prefs.pin_map(
        "tm_synth_circuit_01",
        comparability_key=tas_run.context.comparability_key(),
        hypothesis_id=None,
    )

    # Before analysis: compiles cleanly with empty cues (delta/line HUD only).
    pre_brief = compile_overlay_brief(
        store,
        map_uid="tm_synth_circuit_01",
        ruleset="standard_no_tas",
        prefs_store=prefs,
    )
    assert pre_brief.ruleset == "standard_no_tas"
    assert pre_brief.comparability_key == base_run.context.comparability_key()
    assert pre_brief.cues == []
    assert pre_brief.valid_line_count >= 1
    assert len(pre_brief.track_points) >= 100

    # After M1 analysis: cues appear from PROPOSED hypotheses without auto-verifying.
    player_id = base_run.run_id
    _, hyps = analyze_run_against_references(store, player_run_id=player_id)
    assert len(hyps) >= 2

    brief = compile_overlay_brief(
        store,
        map_uid="tm_synth_circuit_01",
        ruleset="standard_no_tas",
        prefs_store=prefs,
    )
    assert len(brief.cues) >= 1
    brake_cues = [
        c for c in brief.cues if any(p.metric_key == "brake_overlap_ms" for p in c.predicates)
    ]
    if brake_cues:
        # BRAKING_PROFILE carries both brake_overlap_ms AND exit_speed_kmh.
        assert len(brake_cues[0].predicates) >= 2

    # Pin second hypothesis to priority #1 cleanly.
    second_hyp = hyps[1]
    prefs.pin_map(
        "tm_synth_circuit_01",
        comparability_key=second_hyp.comparability_key,
        hypothesis_id=second_hyp.hypothesis_id,
    )
    pinned_brief = compile_overlay_brief(
        store,
        map_uid="tm_synth_circuit_01",
        ruleset="standard_no_tas",
        prefs_store=prefs,
    )
    assert pinned_brief.pinned_hypothesis_id == second_hyp.hypothesis_id
    assert pinned_brief.cues[0].hypothesis_id == second_hyp.hypothesis_id

    # Verify M1 hypotheses remain PROPOSED and unmutated.
    for h in store.list_hypotheses(comparability_key=second_hyp.comparability_key):
        assert h.status == HypothesisStatus.PROPOSED
        assert h.followup_run_ids == []

    with pytest.raises(OverlayNotFoundError):
        compile_overlay_brief(store, map_uid="nonexistent_uid", ruleset="standard_no_tas")
    with pytest.raises(OverlayValidationError):
        compile_overlay_brief(
            store,
            map_uid="tm_synth_circuit_01",
            ruleset="standard_no_tas",
            hypothesis_id="does_not_exist",
        )


def test_brief_requires_reference_runs(tmp_path: Path) -> None:
    store = LocalRunStore(tmp_path / "store")
    suite = generate_synthetic_suite()
    store.save_run(suite["baseline_runs"][-1])
    with pytest.raises(OverlayNoReferencesError):
        compile_overlay_brief(store, map_uid="tm_synth_circuit_01", ruleset="standard_no_tas")


def test_state_machine_countdown_lookahead_passed_and_missed_flashes(tmp_path: Path) -> None:
    store = LocalRunStore(tmp_path / "store")
    suite = generate_synthetic_suite()
    base = suite["baseline_runs"][-1]
    complied = suite["complied_runs"][0]
    for r in [*suite["refs"], base, complied]:
        store.save_run(r)

    _, hyps = analyze_run_against_references(store, player_run_id=base.run_id)
    brief = compile_overlay_brief(store, map_uid="tm_synth_circuit_01", ruleset="standard_no_tas")
    assert len(brief.cues) >= 1

    # Complied follow-up replay with countdown frames.
    complied_pre = _make_run_with_prestart(complied)
    complied_frames = simulate_overlay_on_run(brief, complied_pre)

    pre_frames = [f for f in complied_frames if f.mode == "prestart"]
    assert len(pre_frames) == 2
    assert pre_frames[0].active_cue is not None
    assert pre_frames[0].delta_ms is None

    racing_before_cue = [
        f
        for f in complied_frames
        if f.mode == "racing" and f.s_m < brief.cues[0].cue_start_m
    ]
    assert racing_before_cue
    assert racing_before_cue[0].active_cue is None

    complied_flashes = [f.flash for f in complied_frames if f.flash is not None]
    assert complied_flashes
    assert any(fl.verdict == "passed" for fl in complied_flashes)

    # Verify flash expires strictly after 2.5s.
    first_flash = complied_flashes[0]
    post_expiry = [
        f
        for f in complied_frames
        if f.t_ms > first_flash.expires_t_ms
        and f.flash is not None
        and f.flash.hypothesis_id == first_flash.hypothesis_id
    ]
    assert post_expiry == []

    # Baseline non-complied run misses its primary target.
    base_frames = simulate_overlay_on_run(brief, base)
    base_flashes = [f.flash for f in base_frames if f.flash is not None]
    assert any(fl.verdict == "missed" for fl in base_flashes)

    # Hypotheses remain unchanged in store.
    assert len(hyps) == len(store.list_hypotheses())


def test_multi_predicate_failure_and_unsupported_metric_honesty(tmp_path: Path) -> None:
    store = LocalRunStore(tmp_path / "store")
    suite = generate_synthetic_suite()
    base = suite["baseline_runs"][-1]
    complied = suite["complied_runs"][0]
    for r in [*suite["refs"], base]:
        store.save_run(r)
    analyze_run_against_references(store, player_run_id=base.run_id)
    brief = compile_overlay_brief(store, map_uid="tm_synth_circuit_01", ruleset="standard_no_tas")
    cue = brief.cues[0]

    # Case 1: One predicate impossible (exit_speed_kmh >= 999) + one trivially passing => MISSED.
    impossible_second = cue.model_copy(
        update={
            "predicates": [
                cue.predicates[0].model_copy(
                    update={
                        "metric_key": "brake_overlap_ms",
                        "operator": "le",
                        "target_low": 99999.0,
                    }
                ),
                cue.predicates[0].model_copy(
                    update={"metric_key": "exit_speed_kmh", "operator": "ge", "target_low": 999.0}
                ),
            ]
        }
    )
    impossible_brief = brief.model_copy(update={"cues": [impossible_second]})
    frames_imp = simulate_overlay_on_run(impossible_brief, complied)
    flashes_imp = [f.flash for f in frames_imp if f.flash is not None]
    assert flashes_imp and flashes_imp[0].verdict == "missed"

    # Case 2: Unsupported live metric => honest "info" verdict instead of false pass.
    unsupported_cue = cue.model_copy(
        update={
            "predicates": [
                cue.predicates[0].model_copy(
                    update={"metric_key": "mystery_metric", "live_supported": False}
                )
            ]
        }
    )
    info_brief = brief.model_copy(update={"cues": [unsupported_cue]})
    frames_info = simulate_overlay_on_run(info_brief, complied)
    flashes_info = [f.flash for f in frames_info if f.flash is not None]
    assert flashes_info and flashes_info[0].verdict == "info"


def test_respawn_recovery_and_3d_crossover_disambiguation(tmp_path: Path) -> None:
    store = LocalRunStore(tmp_path / "store")
    suite = generate_synthetic_suite()
    for r in suite["refs"]:
        store.save_run(r)
    brief = compile_overlay_brief(store, map_uid="tm_synth_circuit_01", ruleset="standard_no_tas")

    # Test >25m respawn jump recovery along real synthetic track.
    machine = OverlayStateMachine(brief)
    early = brief.track_points[10]
    far_jump = brief.track_points[120]
    f1 = machine.step(t_ms=500, x=early.x, y=early.y, z=early.z, speed_ms=40.0)
    assert abs(f1.s_m - early.s_m) < 5.0
    assert f1.respawn_resets == 0

    # Jump > 25m away immediately without traversing middle corridor.
    f2 = machine.step(t_ms=600, x=far_jump.x, y=far_jump.y, z=far_jump.z, speed_ms=30.0)
    assert f2.respawn_resets == 1
    assert abs(f2.s_m - far_jump.s_m) < 5.0

    # Test 3D (x, y, z) disambiguation across stacked elevations at identical XZ coordinates.
    pt0 = brief.track_points[0].model_copy(update={"s_m": 0.0, "x": 10.0, "y": 0.0, "z": 10.0})
    pt1 = brief.track_points[1].model_copy(update={"s_m": 20.0, "x": 10.0, "y": 15.0, "z": 10.0})
    bridge_brief = brief.model_copy(update={"track_points": [pt0, pt1], "cues": []})
    bridge_machine = OverlayStateMachine(bridge_brief)
    upper_deck = bridge_machine.step(t_ms=100, x=10.0, y=14.9, z=10.0, speed_ms=20.0)
    assert abs(upper_deck.s_m - 20.0) < 1.0
