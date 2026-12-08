"""Regression coverage for the watcher receipt deletion and cancellation batches."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from vektor.watcher.db import PriorWatcherReceiptState, WatcherStore


def _seed_receipts(store: WatcherStore, count: int) -> tuple[PriorWatcherReceiptState, ...]:
    return tuple(
        PriorWatcherReceiptState.from_receipt(
            store.upsert_receipt(
                store.base_dir / f"capture-{index}.jsonl",
                source_id=f"source-{index}",
                status="duplicate" if index % 2 else "ingested",
                file_size=100 + index,
                mtime_ns=index,
                content_sha256=f"digest-{index}",
                run_id="run",
                duplicate_of_path="original.jsonl" if index % 2 else None,
                is_reference=bool(index % 2),
                analysis_status="analyzed",
                attempt_count=index + 1,
                next_retry_at=42.5,
                last_error=f"earlier-{index}",
                source_missing=bool(index % 2),
            )
        )
        for index in range(count)
    )


@pytest.mark.parametrize("count", [1, 2, 10])
def test_receipt_batches_bump_once_and_restore_exact_prior_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, count: int
) -> None:
    store = WatcherStore(tmp_path)
    untargeted = store.upsert_receipt(
        tmp_path / "already-ignored.jsonl", source_id="other", status="ignored", run_id="run"
    )
    priors = _seed_receipts(store, count)
    original = [store.get_receipt(prior.source_path) for prior in priors]
    before_revision = store.get_revision()
    marked_at = "2026-12-08T00:00:00.000000+00:00"
    monkeypatch.setattr("vektor.watcher.db.utc_now_iso", lambda: marked_at)

    marked = store.mark_receipts_ignored_snapshot(priors)

    assert marked.committed
    assert marked.revision == store.get_revision() == before_revision + 1
    assert not marked.conflicts
    assert tuple(marker.source_path for marker in marked.markers) == tuple(
        prior.source_path for prior in priors
    )
    for expected, marker in zip(original, marked.markers, strict=True):
        assert expected is not None
        assert marker.stage1_watcher_revision == marked.revision
        assert marker.updated_at == marked_at
        assert store.get_receipt(marker.source_path) == replace(
            expected, status="ignored", last_error="deleted_by_operator", updated_at=marked_at
        )

    restored_at = "2026-12-08T00:00:01.000000+00:00"
    monkeypatch.setattr("vektor.watcher.db.utc_now_iso", lambda: restored_at)

    restored = store.restore_receipts_batch_if_unchanged(
        tuple(zip(priors, marked.markers, strict=True))
    )

    assert restored.committed
    assert restored.revision == store.get_revision() == before_revision + 2
    assert restored.restored_paths == tuple(prior.source_path for prior in priors)
    assert not restored.conflicts
    for expected in original:
        assert expected is not None
        assert store.get_receipt(expected.source_path) == replace(expected, updated_at=restored_at)
    assert store.get_receipt(untargeted.source_path) == untargeted


def test_stage1_precheck_reports_drift_and_missing_receipts_without_writes(
    tmp_path: Path,
) -> None:
    store = WatcherStore(tmp_path)
    priors = _seed_receipts(store, 2)
    store.mark_source_missing(priors[-1].source_path, missing=False)
    missing = priors[-1].model_copy(update={"source_path": str(tmp_path / "missing.jsonl")})
    before_revision = store.get_revision()
    before_rows = store.list_all_receipts()

    result = store.mark_receipts_ignored_snapshot((*priors, missing))

    assert not result.committed
    assert not result.markers
    assert result.revision == store.get_revision() == before_revision
    assert store.list_all_receipts() == before_rows
    assert [conflict.source_path for conflict in result.conflicts] == [
        priors[-1].source_path,
        missing.source_path,
    ]
    assert result.conflicts[0].actual == store.get_receipt(priors[-1].source_path)
    assert result.conflicts[1].actual is None


def test_stage1_precheck_detects_timestamp_only_drift(tmp_path: Path) -> None:
    store = WatcherStore(tmp_path)
    (prior,) = _seed_receipts(store, 1)
    stale = prior.model_copy(update={"updated_at": f"{prior.updated_at}-stale"})
    before_revision = store.get_revision()

    result = store.mark_receipts_ignored_snapshot((stale,))

    assert not result.committed
    assert len(result.conflicts) == 1
    assert result.conflicts[0].actual == store.get_receipt(prior.source_path)
    assert store.get_revision() == before_revision


def test_cancel_rejects_entire_batch_on_final_marker_mismatch(tmp_path: Path) -> None:
    store = WatcherStore(tmp_path)
    priors = _seed_receipts(store, 2)
    marked = store.mark_receipts_ignored_snapshot(priors)
    wrong = marked.markers[-1].model_copy(update={"updated_at": "wrong"})
    before_rows = store.list_all_receipts()

    result = store.restore_receipts_batch_if_unchanged(
        ((priors[0], marked.markers[0]), (priors[1], wrong))
    )

    assert not result.committed
    assert not result.restored_paths
    assert result.revision == store.get_revision() == marked.revision
    assert store.list_all_receipts() == before_rows
    (conflict,) = result.conflicts
    assert conflict.source_path == wrong.source_path
    assert conflict.actual == store.get_receipt(wrong.source_path)
    assert conflict.expected_stage1_updated_at == "wrong"


def test_cancel_refuses_unproven_stage1_revision(tmp_path: Path) -> None:
    store = WatcherStore(tmp_path)
    (prior,) = _seed_receipts(store, 1)
    marked = store.mark_receipts_ignored_snapshot((prior,))
    unknown = marked.markers[0].model_copy(update={"stage1_watcher_revision": None})
    before_rows = store.list_all_receipts()

    result = store.restore_receipts_batch_if_unchanged(((prior, unknown),))

    assert not result.committed
    assert not result.restored_paths
    assert result.revision == store.get_revision() == marked.revision
    assert store.list_all_receipts() == before_rows
    assert result.conflicts[0].expected_stage1_revision is None


def test_cancel_detects_same_timestamp_aba(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("vektor.watcher.db.utc_now_iso", lambda: "2026-12-08T00:00:00.000000+00:00")
    store = WatcherStore(tmp_path)
    priors = _seed_receipts(store, 2)
    marked = store.mark_receipts_ignored_snapshot(priors)
    before_rows = store.list_all_receipts()
    store.mark_source_missing(priors[0].source_path)
    store.mark_source_missing(priors[0].source_path, missing=False)
    assert store.list_all_receipts() == before_rows

    result = store.restore_receipts_batch_if_unchanged(
        tuple(zip(priors, marked.markers, strict=True))
    )

    assert not result.committed
    assert not result.restored_paths
    assert result.revision == store.get_revision() == marked.revision + 2
    assert store.list_all_receipts() == before_rows
    assert len(result.conflicts) == len(priors)
    for conflict in result.conflicts:
        assert conflict.expected_stage1_revision == marked.revision
        assert conflict.actual_watcher_revision == result.revision


def test_empty_receipt_batches_leave_revision_unchanged(tmp_path: Path) -> None:
    store = WatcherStore(tmp_path)
    _seed_receipts(store, 1)
    before_revision = store.get_revision()

    marked = store.mark_receipts_ignored_snapshot(())
    restored = store.restore_receipts_batch_if_unchanged(())

    assert marked.committed and restored.committed
    assert not marked.markers and not restored.restored_paths
    assert marked.revision == restored.revision == store.get_revision() == before_revision
