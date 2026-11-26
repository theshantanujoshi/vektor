"""End-to-end M1-A integration test covering store, pipeline, and CLI demo."""

from pathlib import Path

from typer.testing import CliRunner

from runlens.adapters.trackmania.synthetic import (
    build_synthetic_circuit_geometry,
    generate_synthetic_suite,
)
from runlens.cli import app
from runlens.core.schema import HypothesisStatus
from runlens.pipeline import analyze_run_against_references, verify_hypothesis_on_runs
from runlens.storage.store import LocalRunStore


def test_m1a_pipeline_roundtrip_with_sqlite_and_npz(tmp_path: Path) -> None:
    suite = generate_synthetic_suite()
    refs = suite["refs"]
    base_runs = suite["baseline_runs"]
    complied_runs = suite["complied_runs"]
    track = build_synthetic_circuit_geometry(suite["spec"], refs)  # type: ignore[arg-type]

    store = LocalRunStore(tmp_path)
    for r in [*refs, *base_runs]:  # type: ignore[misc]
        store.save_run(r)

    target = base_runs[-1]  # type: ignore[index]
    reloaded = store.load_run(target.run_id)
    assert len(reloaded.observations) == len(target.observations)
    assert reloaded.context.comparability_key() == target.context.comparability_key()

    report, hypotheses = analyze_run_against_references(
        store,
        player_run_id=target.run_id,
        reference_run_ids=[r.run_id for r in refs],  # type: ignore[union-attr]
        track_geometry=track,
    )
    assert len(report.attributions) >= 2
    assert len(hypotheses) >= 1

    for c in complied_runs:  # type: ignore[attr-defined]
        store.save_run(c)

    # Verify lean M1 inference limit: at most 3 distinct decision types.
    persisted_target = store.load_run(target.run_id)
    decision_types = {d.decision_type for d in persisted_target.decisions}
    assert decision_types.issubset({"braking_decision", "line_decision", "throttle_decision"})
    assert len(persisted_target.outcome.segment_outcomes) == 5

    verdict = verify_hypothesis_on_runs(
        store,
        hypothesis_id=hypotheses[0].hypothesis_id,
        followup_run_ids=[c.run_id for c in complied_runs],  # type: ignore[union-attr]
        track_geometry=track,
    )
    assert verdict.status == HypothesisStatus.SUPPORTED
    assert store.load_hypothesis(verdict.hypothesis_id).status == HypothesisStatus.SUPPORTED

    weak_summary = store.get_player_weakness_summary(
        player_id="local_player", comparability_key=target.context.comparability_key()
    )
    assert any("seg_02_corner_left" in k for k in weak_summary)


def test_cli_demo_succeeds() -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["demo"])
    assert result.exit_code == 0, result.output
    assert "Most supported explanation" in result.output
    assert "SUPPORTED" in result.output
