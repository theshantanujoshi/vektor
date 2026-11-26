"""Unit tests for lossless storage round-trip, snapshot persistence, and CLI subcommands."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from runlens.adapters.trackmania.synthetic import (
    build_synthetic_circuit_geometry,
    generate_synthetic_suite,
    simulate_synthetic_run,
)
from runlens.cli import app
from runlens.core.schema import (
    AttributionFactor,
    CanonicalRun,
    DataSource,
    PerformanceAttribution,
    Provenance,
    RawObservation,
    RunContext,
    RunOutcome,
    Vec3,
)
from runlens.pipeline import analyze_run_against_references, verify_hypothesis_on_runs
from runlens.storage.store import LocalRunStore


def test_store_roundtrip_preserves_heading_up_custom_keys_and_per_frame_provenance(
    tmp_path: Path,
) -> None:
    store = LocalRunStore(tmp_path / "store")
    p0 = Provenance(
        source=DataSource.GAME_TELEMETRY,
        adapter_id="a1",
        adapter_version="0.1",
        confidence=0.99,
        evidence_refs=["raw0"],
    )
    p1 = Provenance(
        source=DataSource.MANUAL_IMPORT,
        adapter_id="a2",
        adapter_version="0.2",
        confidence=0.81,
        evidence_refs=["raw1"],
        note="patched frame",
    )
    ctx = RunContext(
        game="generic_game",
        game_version="1.0",
        platform="pc",
        category="any_percent",
        ruleset="standard",
        map_or_seed="seed_99",
    )
    obs = [
        RawObservation(
            obs_id="o0",
            run_id="../evil/run:1",
            seq=10,
            t_ms=0,
            pos=Vec3(x=0.0, y=1.0, z=2.0),
            vel=Vec3(x=1.0, y=0.0, z=20.0),
            speed_ms=20.0,
            heading=Vec3(x=0.0, y=0.0, z=1.0),
            up=Vec3(x=0.0, y=1.0, z=0.0),
            inputs={"steer": 0.25, "throttle": 1.0, "brake": 0.0, "clutch": 0.5},
            extras={"gear": 3, "mean_slip": 0.1, "surface": "dirt", "rpm": 7400.0, "zone": "t1"},
            provenance=p0,
        ),
        RawObservation(
            obs_id="o1",
            run_id="../evil/run:1",
            seq=25,
            t_ms=17,
            pos=Vec3(x=0.0, y=1.0, z=2.34),
            vel=Vec3(x=1.0, y=0.0, z=21.0),
            speed_ms=21.0,
            heading=None,
            up=None,
            inputs={"steer": -0.1, "throttle": 0.8, "brake": 0.0, "clutch": 0.0},
            extras={"gear": 3, "mean_slip": 0.15, "surface": "asphalt", "rpm": 7650.0},
            provenance=p1,
        ),
    ]
    run = CanonicalRun(
        run_id="../evil/run:1",
        player_id="tester",
        context=ctx,
        observations=obs,
        outcome=RunOutcome(run_id="../evil/run:1", total_time_ms=17.0),
    )

    store.save_run(run)
    # Must sanitize path inside store.obs_dir (no path traversal outside obs_dir).
    npz_files = list(store.obs_dir.glob("*.npz"))
    assert len(npz_files) == 1
    assert npz_files[0].resolve().parent == store.obs_dir.resolve()

    loaded = store.load_run("../evil/run:1")
    assert loaded.observations[0].heading == Vec3(x=0.0, y=0.0, z=1.0)
    assert loaded.observations[0].up == Vec3(x=0.0, y=1.0, z=0.0)
    assert loaded.observations[1].heading is None
    assert loaded.observations[1].up is None
    assert loaded.observations[0].inputs["clutch"] == 0.5
    assert loaded.observations[0].extras["rpm"] == 7400.0
    assert loaded.observations[0].extras["zone"] == "t1"
    assert loaded.observations[0].provenance == p0
    assert loaded.observations[1].provenance == p1


def test_store_save_attributions_replaces_stale_rows_for_target_run(tmp_path: Path) -> None:
    store = LocalRunStore(tmp_path / "store")
    prov = Provenance(
        source=DataSource.INFERRED, adapter_id="att", adapter_version="0.1", confidence=0.8
    )
    a1 = PerformanceAttribution(
        attribution_id="run_x_seg2_rank1",
        target_run_id="run_x",
        reference_run_ids=["ref1"],
        comparability_key="ck1",
        segment_id="seg_02",
        rank=1,
        support_label="most_supported_explanation",
        deficit_ms_low=100.0,
        deficit_ms_median=120.0,
        deficit_ms_high=140.0,
        onset_s_m=200.0,
        onset_offset_before_segment_m=10.0,
        primary_factor=AttributionFactor.BRAKING_PROFILE,
        sample_size_refs=1,
        explanation_summary="Most supported explanation",
        provenance=prov,
    )
    a2 = a1.model_copy(
        update={
            "attribution_id": "run_x_seg2_rank2",
            "rank": 2,
            "support_label": "plausible_alternative",
            "primary_factor": AttributionFactor.LINE_GEOMETRY,
        }
    )
    store.save_attributions([a1, a2])
    assert len(store.list_attributions("run_x")) == 2

    store.save_attributions([a1])
    reloaded = store.list_attributions("run_x")
    assert len(reloaded) == 1
    assert reloaded[0].rank == 1


def test_verify_uses_persisted_track_snapshot_when_new_reference_added(tmp_path: Path) -> None:
    suite = generate_synthetic_suite()
    refs = suite["refs"]
    base_runs = suite["baseline_runs"]
    complied_runs = suite["complied_runs"]
    track = build_synthetic_circuit_geometry(suite["spec"], refs)  # type: ignore[arg-type]

    store = LocalRunStore(tmp_path / "store")
    for r in [*refs, *base_runs]:  # type: ignore[misc]
        store.save_run(r)

    target = base_runs[-1]  # type: ignore[index]
    _, hyps = analyze_run_against_references(
        store,
        player_run_id=target.run_id,
        reference_run_ids=[r.run_id for r in refs],  # type: ignore[union-attr]
        track_geometry=track,
    )
    assert hyps[0].track_snapshot_id is not None

    # Add a wildly different reference run sharing comparability_key after analysis.
    alt = simulate_synthetic_run(
        suite["spec"],  # type: ignore[arg-type]
        run_id="late_alt_ref",
        player_id="late_pro",
        scenario="route_divergence",
        seed=909,
        is_reference=True,
    )
    store.save_run(alt)
    for c in complied_runs:  # type: ignore[attr-defined]
        store.save_run(c)

    # Verification WITHOUT explicit track_geometry must still use the persisted snapshot.
    verdict = verify_hypothesis_on_runs(
        store,
        hypothesis_id=hyps[0].hypothesis_id,
        followup_run_ids=[c.run_id for c in complied_runs],  # type: ignore[union-attr]
    )
    assert verdict.segment_id == hyps[0].segment_id
    assert verdict.evaluation_summary["adhered_runs"] == 3


def test_cli_ingest_analyze_verify_history_roundtrip(tmp_path: Path) -> None:
    suite = generate_synthetic_suite()
    ref_run = suite["refs"][0]  # type: ignore[index]
    base_run = suite["baseline_runs"][-1]  # type: ignore[index]
    comp_runs = suite["complied_runs"]  # type: ignore[index]

    def _to_jsonl(path: Path, run: CanonicalRun) -> None:
        meta = {
            "type": "metadata",
            "run_id": run.run_id,
            "map_uid": run.context.map_or_seed,
            "map_name": run.context.map_name,
            "ruleset": run.context.ruleset,
            "patch": run.context.patch,
        }
        lines = [json.dumps(meta)]
        for o in run.observations:
            lines.append(
                json.dumps(
                    {
                        "t_ms": o.t_ms,
                        "pos": [o.pos.x, o.pos.y, o.pos.z],
                        "vel": [o.vel.x, o.vel.y, o.vel.z],
                        "speed_ms": o.speed_ms,
                        "steer": o.inputs["steer"],
                        "throttle": o.inputs["throttle"],
                        "brake": o.inputs["brake"],
                        "gear": o.extras["gear"],
                        "mean_slip": o.extras["mean_slip"],
                        "surface": o.extras["surface"],
                    }
                )
            )
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    data_dir = tmp_path / "runlens_home"
    ref_file = tmp_path / "ref.jsonl"
    base_file = tmp_path / "base.jsonl"
    _to_jsonl(ref_file, ref_run)
    _to_jsonl(base_file, base_run)

    runner = CliRunner()
    res_ref = runner.invoke(
        app,
        [
            "ingest",
            str(ref_file),
            "--ref",
            "--player-id",
            "pro_cli",
            "--map-uid",
            "CLI_MAP_01",
            "--ruleset",
            "standard_no_tas",
            "--data-dir",
            str(data_dir),
        ],
    )
    assert res_ref.exit_code == 0, res_ref.output

    res_base = runner.invoke(
        app,
        [
            "ingest",
            str(base_file),
            "--player-id",
            "local_player",
            "--map-uid",
            "CLI_MAP_01",
            "--ruleset",
            "standard_no_tas",
            "--data-dir",
            str(data_dir),
        ],
    )
    assert res_base.exit_code == 0, res_base.output

    res_analyze = runner.invoke(
        app, ["analyze", base_run.run_id, "--data-dir", str(data_dir)]
    )
    assert res_analyze.exit_code == 0, res_analyze.output
    assert "Most supported explanation" in res_analyze.output

    store = LocalRunStore(data_dir)
    hyps = store.list_hypotheses()
    assert len(hyps) >= 1
    hyp_id = hyps[0].hypothesis_id

    followup_ids: list[str] = []
    for idx, cr in enumerate(comp_runs):  # type: ignore[arg-type]
        f_path = tmp_path / f"comp_{idx}.jsonl"
        _to_jsonl(f_path, cr)
        r = runner.invoke(
            app,
            [
                "ingest",
                str(f_path),
                "--map-uid",
                "CLI_MAP_01",
                "--ruleset",
                "standard_no_tas",
                "--data-dir",
                str(data_dir),
            ],
        )
        assert r.exit_code == 0, r.output
        followup_ids.append(cr.run_id)

    verify_args = ["verify", hyp_id, "--data-dir", str(data_dir)]
    for fid in followup_ids:
        verify_args.extend(["--runs", fid])
    res_verify = runner.invoke(app, verify_args)
    assert res_verify.exit_code == 0, res_verify.output
    assert "SUPPORTED" in res_verify.output

    res_hist = runner.invoke(
        app,
        [
            "history",
            "--player-id",
            "local_player",
            "--comparability-key",
            hyps[0].comparability_key,
            "--data-dir",
            str(data_dir),
        ],
    )
    assert res_hist.exit_code == 0, res_hist.output
    assert "CLI_MAP_01" in res_hist.output
