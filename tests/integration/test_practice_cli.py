"""Exercise practice workflows through the registered local CLI."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner, Result

from vektor.adapters.trackmania.synthetic import generate_synthetic_suite
from vektor.cli import app
from vektor.pipeline import analyze_run_against_references
from vektor.practice.cli import _open_service
from vektor.practice.service import PracticeService
from vektor.storage.store import LocalRunStore


def _invoke(data_dir: Path, *args: str) -> Result:
    return CliRunner().invoke(app, [*args, "--data-dir", str(data_dir)])


def _json(data_dir: Path, *args: str) -> Any:
    result = _invoke(data_dir, *args)
    assert result.exit_code == 0, result.output or repr(result.exception)
    return json.loads(result.stdout)


def test_session_commands_and_progression(tmp_path: Path) -> None:
    store = LocalRunStore(tmp_path)
    runs = generate_synthetic_suite()["baseline_runs"][:3]
    for run in runs:
        store.save_run(run)
    key = runs[0].context.comparability_key()
    target = ("--player-id", runs[0].player_id, "--comparability-key", key)

    opened = _json(tmp_path, "session", "start", *target, "--title", "Morning")
    session_id = opened["session_id"]
    conflict = _invoke(tmp_path, "session", "start", *target, "--keep-existing")
    assert conflict.exit_code == 1
    assert "SESSION_CONFLICT" in conflict.stderr
    listed = _json(tmp_path, "session", "list", *target, "--status", "open")
    assert listed == [opened]
    renamed = _json(tmp_path, "session", "rename", session_id, "Warm-up")
    assert renamed["title"] == "Warm-up"

    for run in runs[:2]:
        membership = _json(tmp_path, "session", "assign", session_id, run.run_id)
        assert membership["session_id"] == session_id
    split = _json(
        tmp_path, "session", "split", session_id, "--runs", runs[1].run_id, "--title", "Review"
    )
    assert split["session_id"] != session_id
    assert _json(tmp_path, "session", "close", session_id)["status"] == "closed"
    imported = _json(tmp_path, "session", "backfill", *target)
    assert imported["source"] == "backfill"
    assert _json(tmp_path, "session", "backfill", *target) is None

    progression = _json(tmp_path, "progression", *target)
    assert {run["run_id"]: run["session_id"] for run in progression["runs"]} == {
        runs[0].run_id: session_id,
        runs[1].run_id: split["session_id"],
        runs[2].run_id: imported["session_id"],
    }


def test_curation_reference_delete_and_restore_tombstone(tmp_path: Path) -> None:
    store = LocalRunStore(tmp_path)
    run = generate_synthetic_suite()["baseline_runs"][0]
    store.save_run(run)

    excluded = _json(tmp_path, "run", "exclude", run.run_id, "--reason", "Interrupted")
    assert excluded["curation_status"] == "excluded"
    excluded_reference = _invoke(tmp_path, "run", "reference", run.run_id)
    assert excluded_reference.exit_code == 1
    assert "RUN_EXCLUDED" in excluded_reference.stderr
    assert _json(tmp_path, "run", "restore", run.run_id)["curation_status"] == "active"
    assert _json(tmp_path, "run", "reference", run.run_id)["is_reference"] is True
    assert (
        _json(tmp_path, "run", "reference", run.run_id, "--no-reference")["is_reference"] is False
    )

    unacknowledged = _invoke(tmp_path, "run", "delete", run.run_id)
    assert unacknowledged.exit_code == 2
    assert "DELETE_ACK_REQUIRED" in unacknowledged.output
    assert store.load_run(run.run_id) == run
    assert _json(tmp_path, "tombstone", "list") == []

    deleted = _json(tmp_path, "run", "delete", run.run_id, "--yes", "--reason", "Discard")
    assert deleted["stage"] == "finalized"
    assert deleted["all_requested_files_removed"]
    tombstone_id = deleted["tombstone_id"]
    active = _json(tmp_path, "tombstone", "list", "--status", "active")
    assert [record["tombstone_id"] for record in active] == [tombstone_id]
    irreversible = _invoke(tmp_path, "run", "cancel-delete", run.run_id)
    assert irreversible.exit_code == 1
    assert "DELETION_IRREVERSIBLE" in irreversible.stderr

    restored = _json(tmp_path, "tombstone", "restore", tombstone_id, "--reason", "Reviewed")
    assert restored["future_ingestion_unblocked"]
    assert not restored["core_data_resurrected"]
    with pytest.raises(KeyError):
        store.load_run(run.run_id)


def test_cancel_delete_and_missing_run_have_distinct_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _open_service(tmp_path)
    run = generate_synthetic_suite()["baseline_runs"][0]
    service.run_store.save_run(run)

    def interrupt(*args: object) -> None:
        raise RuntimeError("Interrupted before watcher tombstoning")

    with monkeypatch.context() as patch:
        patch.setattr(PracticeService, "_stage_watcher", interrupt)
        with pytest.raises(RuntimeError, match="Interrupted"):
            service.delete_run(run.run_id)

    pending = _invoke(tmp_path, "run", "exclude", run.run_id)
    missing = _invoke(tmp_path, "run", "exclude", "missing-run")
    assert pending.exit_code == missing.exit_code == 1
    assert "RUN_PENDING_DELETION" in pending.stderr
    assert "RUN_NOT_FOUND" in missing.stderr

    cancelled = _json(tmp_path, "run", "cancel-delete", run.run_id)
    assert cancelled["cancelled"] and cancelled["complete_rollback"]
    assert cancelled["watcher_rollback_status"] == "skipped_not_modified"
    assert service.run_store.load_run(run.run_id) == run


def test_verify_staged_uses_cohort_and_keeps_explicit_runs_mode(tmp_path: Path) -> None:
    suite = generate_synthetic_suite()
    service = _open_service(tmp_path)
    for run in [*suite["refs"], *suite["baseline_runs"]]:
        service.run_store.save_run(run)
    _, hypotheses = analyze_run_against_references(
        service.run_store, player_run_id=suite["baseline_runs"][-1].run_id
    )
    for run in suite["complied_runs"]:
        service.run_store.save_run(run)
    hypothesis_id = hypotheses[0].hypothesis_id
    followups = [run.run_id for run in suite["complied_runs"]]

    no_mode = _invoke(tmp_path, "verify", hypothesis_id)
    both_modes = _invoke(tmp_path, "verify", hypothesis_id, "--staged", "--runs", followups[0])
    assert no_mode.exit_code == both_modes.exit_code == 2
    explicit = _invoke(tmp_path, "verify", hypotheses[1].hypothesis_id, "--runs", followups[0])
    assert explicit.exit_code == 0, explicit.output or repr(explicit.exception)
    assert hypotheses[1].hypothesis_id in explicit.stdout

    started = _json(tmp_path, "cohort", "start", hypothesis_id)
    assert started["hypothesis_status"] == "testing"
    nothing_staged = _invoke(tmp_path, "verify", hypothesis_id, "--staged")
    assert nothing_staged.exit_code == 1
    assert "NO_STAGED_RUNS" in nothing_staged.stderr
    for run_id in followups:
        _json(tmp_path, "cohort", "stage", hypothesis_id, run_id)
    assert _json(tmp_path, "cohort", "staged-runs", hypothesis_id) == followups

    verified = _json(tmp_path, "verify", hypothesis_id, "--staged")
    assert verified["hypothesis_id"] == hypothesis_id
    assert verified["staged_run_ids"] == followups
    assert verified["status_sync"] == "in_sync"
