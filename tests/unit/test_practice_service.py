"""Practice workflows through the service and the canonical run store."""

from __future__ import annotations

from pathlib import Path

import pytest

import vektor.practice as practice
from vektor.adapters.trackmania.synthetic import generate_synthetic_suite
from vektor.core.schema import CanonicalRun
from vektor.practice.fingerprint import compute_file_raw_sha256
from vektor.practice.tombstones import RunPendingDeletionError, check_ingestion_tombstone
from vektor.storage.store import LocalRunStore
from vektor.watcher.db import WatcherStore


@pytest.fixture(scope="module")
def practice_run() -> CanonicalRun:
    return generate_synthetic_suite()["baseline_runs"][0]


def test_session_hook_curation_and_progression(
    tmp_path: Path, practice_run: CanonicalRun
) -> None:
    store = LocalRunStore(tmp_path)
    run = practice_run
    store.save_run(run)
    key = run.context.comparability_key()
    service = practice.PracticeService(base_dir=tmp_path, run_store=store)

    session = service.start_session(run.player_id, key, title="Braking")
    assert service.record_ingested_run(run.run_id).session_id == session.session_id
    report = service.get_progression(run.player_id, key)
    assert [point.run_id for point in report.runs] == [run.run_id]
    assert report.best_time_ms == run.outcome.total_time_ms

    service.exclude_run(run.run_id, reason="Interrupted")
    assert service.get_progression(run.player_id, key).runs == ()
    assert store.load_run(run.run_id).run_id == run.run_id
    service.restore_run(run.run_id)
    assert [point.run_id for point in service.get_progression(run.player_id, key).runs] == [
        run.run_id
    ]


def test_open_session_replacement_and_partition(tmp_path: Path) -> None:
    store = practice.PracticeStore(tmp_path / "practice.db")
    first = store.create_session("player", "context", "First")
    with pytest.raises(ValueError, match="open session"):
        store.create_session("player", "context", "Conflict")
    second = store.create_session("player", "context", "Second", close_existing=True)
    assert store.get_session(first.session_id).status == "closed"

    for run_id in ("run-1", "run-2"):
        store.assign_run_to_session(run_id, second.session_id, "context")
    with pytest.raises(ValueError, match="partition"):
        store.split_session(second.session_id, ["run-1", "outside"], title="Invalid")
    assert store.list_session_run_ids(second.session_id) == ["run-1", "run-2"]

    split = store.split_session(second.session_id, ["run-2"], title="Move")
    assert split.status == "closed"
    assert store.list_session_run_ids(split.session_id) == ["run-2"]
    assert store.list_session_run_ids(second.session_id) == ["run-1"]


def test_delete_is_idempotent_and_restoration_only_unblocks_future_ingest(
    tmp_path: Path, practice_run: CanonicalRun
) -> None:
    store = LocalRunStore(tmp_path)
    store.save_run(practice_run)
    service = practice.PracticeService(base_dir=tmp_path, run_store=store)
    session = service.start_session(
        practice_run.player_id, practice_run.context.comparability_key()
    )
    service.assign_run_to_session(practice_run.run_id, session.session_id)

    outcome = service.delete_run(practice_run.run_id)

    assert outcome.stage == "finalized"
    assert outcome.deleted and outcome.obs_npz_status == "unlinked"
    assert outcome.pin_clear_queued and outcome.pin_clear_status == "pending"
    assert service.delete_run(practice_run.run_id).already_deleted
    assert service.practice_store.get_run_session(practice_run.run_id) is None
    restored = service.restore_tombstone(outcome.tombstone_id, reason="Review")
    assert restored.future_ingestion_unblocked
    assert not restored.core_data_resurrected
    with pytest.raises(KeyError):
        store.load_run(practice_run.run_id)


def test_missing_core_after_commit_without_checkpoint_requires_operator_resolution(
    tmp_path: Path, practice_run: CanonicalRun, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = LocalRunStore(tmp_path)
    store.save_run(practice_run)
    service = practice.PracticeService(base_dir=tmp_path, run_store=store)
    observations = list(store.obs_dir.glob("*.npz"))
    assert len(observations) == 1

    def interrupted_checkpoint(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("interrupted checkpoint")

    with monkeypatch.context() as patch:
        patch.setattr(service.practice_store, "mark_core_deleted_tx", interrupted_checkpoint)
        with pytest.raises(RuntimeError, match="interrupted checkpoint"):
            service.delete_run(practice_run.run_id)

    service.reconcile()
    assert service.practice_store.list_pending_deletes()[0].stage == "reconcile_failed"
    assert observations[0].is_file()
    resolution = service.resolve_anomalous_delete(
        practice_run.run_id, action="finalize", reason="Confirmed core commit"
    )
    assert resolution.delete_outcome.stage == "finalized"
    assert not observations[0].exists()


def _capture(root: Path, watcher: WatcherStore, run_id: str) -> Path:
    root.mkdir()
    source = watcher.upsert_source(root, role="player")
    path = root / "run.jsonl"
    path.write_bytes(b"recorded capture")
    info = path.stat()
    watcher.upsert_receipt(
        path, source_id=source.source_id, status="ingested", run_id=run_id,
        file_size=info.st_size, mtime_ns=info.st_mtime_ns,
        content_sha256=compute_file_raw_sha256(path),
    )
    return path


def test_corrupt_archive_uses_verified_capture_and_requeue_requires_receipt(
    tmp_path: Path, practice_run: CanonicalRun
) -> None:
    store = LocalRunStore(tmp_path)
    store.save_run(practice_run)
    watcher = WatcherStore(tmp_path)
    path = _capture(tmp_path / "captures", watcher, practice_run.run_id)
    receipt = watcher.get_receipt(path)
    # A legacy receipt can have only file size and mtime as identity.
    watcher.upsert_receipt(
        path, source_id=receipt.source_id, status="ingested", run_id=receipt.run_id,
        file_size=receipt.file_size, mtime_ns=receipt.mtime_ns,
    )
    next(store.obs_dir.glob("*.npz")).write_bytes(b"truncated archive")
    service = practice.PracticeService(base_dir=tmp_path, run_store=store, watcher_store=watcher)
    deleted = service.delete_run(practice_run.run_id)
    record = service.practice_store.get_active_tombstone(practice_run.run_id)
    assert record.telemetry_sha256 is None
    assert record.raw_file_sha256 == compute_file_raw_sha256(path)
    renamed = practice_run.model_copy(update={"run_id": "alternate"})
    assert check_ingestion_tombstone(tmp_path, renamed, path).matched_by == "raw_file_sha256"

    watcher.upsert_receipt(path, source_id=receipt.source_id, status="failed", run_id="other")
    restored = service.restore_tombstone(
        deleted.tombstone_id, reason="Retest", requeue_watcher=True,
    )
    assert restored.requeue_status == "pending"
    for _ in range(4):
        result = service.reconcile()
    assert any("watcher requeue failed" in error for error in result.errors)
    assert watcher.get_receipt(path).status == "failed"


def test_restore_sibling_hashes_is_atomic_and_old_restore_cannot_undo_a_new_delete(
    tmp_path: Path, practice_run: CanonicalRun, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = LocalRunStore(tmp_path)
    other = practice_run.model_copy(update={"run_id": "sibling"})
    store.save_run(practice_run)
    store.save_run(other)
    service = practice.PracticeService(base_dir=tmp_path, run_store=store)
    target = service.delete_run(practice_run.run_id)

    def pause(*args, **kwargs):
        raise RuntimeError("after recording second deletion")

    with monkeypatch.context() as patch:
        patch.setattr(service, "_advance", pause)
        with pytest.raises(RuntimeError, match="second deletion"):
            service.delete_run(other.run_id)
    with pytest.raises(RunPendingDeletionError) as exc:
        service.restore_tombstone(target.tombstone_id, reason="Retest")
    assert exc.value.run_ids == (other.run_id,)
    assert service.practice_store.get_active_tombstone(practice_run.run_id) is not None
    sibling = service.delete_run(other.run_id)
    restored = service.restore_tombstone(target.tombstone_id, reason="Retest", requeue_watcher=True)
    assert set(restored.restored_tombstone_ids) == {target.tombstone_id, sibling.tombstone_id}
    assert restored.future_ingestion_unblocked
    store.save_run(other)
    newer = service.delete_run(other.run_id)
    retry = service.restore_tombstone(target.tombstone_id, reason="Retry")
    assert retry.already_restored and not retry.future_ingestion_unblocked
    assert service.practice_store.get_active_tombstone(other.run_id).tombstone_id == (
        newer.tombstone_id
    )


@pytest.mark.parametrize("interrupt_after_restore", [False, True])
def test_cancellation_reports_only_watcher_restore_evidence_it_has(
    tmp_path: Path,
    practice_run: CanonicalRun,
    monkeypatch: pytest.MonkeyPatch,
    interrupt_after_restore: bool,
) -> None:
    store = LocalRunStore(tmp_path)
    watcher = WatcherStore(tmp_path)
    store.save_run(practice_run)
    capture = _capture(tmp_path / "captures", watcher, practice_run.run_id)
    service = practice.PracticeService(base_dir=tmp_path, run_store=store, watcher_store=watcher)
    service.exclude_run(practice_run.run_id, reason="Original curation")

    def simulated_interrupt(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("interrupted deletion")

    with monkeypatch.context() as patch:
        patch.setattr(store, "_delete_run_staged_recovery", simulated_interrupt)
        with pytest.raises(RuntimeError, match="interrupted deletion"):
            service.delete_run(practice_run.run_id)

    assert watcher.get_receipt(capture).status == "ignored"
    if interrupt_after_restore:
        with monkeypatch.context() as patch:
            patch.setattr(service.practice_store, "complete_cancel_pending_delete_tx",
                          simulated_interrupt)
            with pytest.raises(RuntimeError, match="interrupted deletion"):
                service.cancel_pending_delete(practice_run.run_id)
        report = service.reconcile().recovered_cancellations[0]
        assert report.watcher_rollback_status == "conflict_preserved"
        assert not report.complete_rollback
        assert not report.restored_watcher_paths
    else:
        report = service.cancel_pending_delete(practice_run.run_id)
        assert report.watcher_rollback_status == "restored_all"
        assert report.complete_rollback
        assert report.restored_watcher_paths == (str(capture),)

    assert report.core_deleted_prevented
    assert watcher.get_receipt(capture).status == "ingested"
    assert service.practice_store.get_curation(practice_run.run_id).reason == "Original curation"
    assert service.practice_store.get_pending_delete(practice_run.run_id) is None


@pytest.mark.parametrize("replaced", [False, True])
def test_source_cleanup_checks_recorded_capture_identity(
    tmp_path: Path, practice_run: CanonicalRun, monkeypatch: pytest.MonkeyPatch, replaced: bool
) -> None:
    store = LocalRunStore(tmp_path)
    watcher = WatcherStore(tmp_path)
    store.save_run(practice_run)
    capture = _capture(tmp_path / "captures", watcher, practice_run.run_id)
    service = practice.PracticeService(base_dir=tmp_path, run_store=store, watcher_store=watcher)

    if replaced:
        original = service.practice_store.mark_core_deleted_tx

        def replace_capture(
            run_id: str, tombstone_id: str, *args: object, **kwargs: object
        ) -> None:
            original(run_id, tombstone_id, *args, **kwargs)
            capture.write_bytes(b"new capture at the same path")

        monkeypatch.setattr(service.practice_store, "mark_core_deleted_tx", replace_capture)

    report = service.delete_run(practice_run.run_id, delete_source_file=True)

    assert report.stage == "finalized"
    if replaced:
        assert capture.read_bytes() == b"new capture at the same path"
        assert report.source_cleanup_status == "partial_unsafe_skipped"
        assert not report.all_requested_files_removed
    else:
        assert not capture.exists()
        assert report.source_cleanup_status == "complete"
        assert report.all_requested_files_removed


def test_stage_one_recovery_records_invariant_evidence(
    tmp_path: Path, practice_run: CanonicalRun, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = LocalRunStore(tmp_path)
    watcher = WatcherStore(tmp_path)
    store.save_run(practice_run)
    capture = _capture(tmp_path / "captures", watcher, practice_run.run_id)
    service = practice.PracticeService(base_dir=tmp_path, run_store=store, watcher_store=watcher)

    def interrupted_checkpoint(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("interrupted watcher checkpoint")

    with monkeypatch.context() as patch:
        patch.setattr(service.practice_store, "mark_watcher_tombstoned_tx", interrupted_checkpoint)
        with pytest.raises(RuntimeError, match="interrupted watcher checkpoint"):
            service.delete_run(practice_run.run_id)

    pending = service.practice_store.get_pending_delete(practice_run.run_id)
    assert pending.stage == "watcher_tombstoning"
    assert pending.stage1_watcher_revision is None
    assert watcher.get_receipt(capture).last_error == "deleted_by_operator"
    report = service.reconcile()
    assert report.invariant_recovered_deletes == report.recovered_deletes == (practice_run.run_id,)
    events = service.practice_store.list_tombstone_audit_events(pending.tombstone_id)
    assert events[0].event_type == "stage1_invariant_recovery"
    assert events[0].recovery_mode == "post_step1b_invariant_only"
