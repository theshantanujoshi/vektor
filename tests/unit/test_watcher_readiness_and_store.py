"""Unit & failure-injection tests for M2-B readiness, receipts, dedup, WAL, and invariants."""

from __future__ import annotations

import ast
import json
import threading
import time
from pathlib import Path

import pytest

from vektor.adapters.trackmania.synthetic import generate_synthetic_suite
from vektor.pipeline import analyze_run_against_references
from vektor.storage.store import LocalRunStore
from vektor.watcher.db import WatcherStore, configure_wal_sqlite
from vektor.watcher.locking import WatcherLock
from vektor.watcher.readiness import (
    IgnoredCaptureError,
    PermanentCaptureError,
    TransientReadinessError,
    probe_telemetry_file,
)
from vektor.watcher.service import TelemetryWatcherService


def _write_openplanet_jsonl(
    path: Path,
    *,
    run_id: str = "op_run_1",
    map_uid: str = "UID_WATCH_01",
    is_spectated_ghost: bool = False,
    n_samples: int = 12,
    include_metadata: bool = True,
    trailing_newline: bool = True,
) -> Path:
    lines: list[str] = []
    if include_metadata:
        lines.append(
            json.dumps(
                {
                    "type": "metadata",
                    "run_id": run_id,
                    "map_uid": map_uid,
                    "map_name": "Watch Test Track",
                    "player_id": "spectated_ghost" if is_spectated_ghost else "local_player",
                    "ruleset": "standard_no_tas",
                    "is_spectated_ghost": is_spectated_ghost,
                }
            )
        )
    for i in range(n_samples):
        lines.append(
            json.dumps(
                {
                    "t_ms": i * 17,
                    "pos": [0.0, 0.5, i * 0.5],
                    "vel": [0.0, 0.0, 30.0],
                    "speed_ms": 30.0,
                    "steer": 0.0,
                    "throttle": 1.0,
                    "brake": 0.0,
                    "gear": 3,
                    "fl_surface": "Asphalt",
                    "ground_contact": True,
                }
            )
        )
    content = "\n".join(lines) + ("\n" if trailing_newline and lines else "")
    path.write_text(content, encoding="utf-8")
    return path


def _write_tmdojo_csv(
    path: Path, *, n_samples: int = 10, z_offset: float = 0.0
) -> Path:
    header = "t_ms,pos.x,pos.y,pos.z,vel.x,vel.y,vel.z,speed_ms,steer,throttle,brake,gear,surface\n"
    rows = [
        f"{i * 17},0.0,0.5,{i * 0.5 + z_offset:.2f},0.0,0.0,30.0,30.0,0.0,1.0,0.0,3,Asphalt\n"
        for i in range(n_samples)
    ]
    path.write_text(header + "".join(rows), encoding="utf-8")
    return path


def test_deterministic_failed_vs_ignored_classification(tmp_path: Path) -> None:
    empty_file = tmp_path / "empty.jsonl"
    empty_file.write_bytes(b"")
    with pytest.raises(PermanentCaptureError, match="Empty telemetry file"):
        probe_telemetry_file(empty_file, role="auto", partial_retry_budget_left=False)

    malformed = tmp_path / "malformed.jsonl"
    malformed.write_text('{"broken":\n', encoding="utf-8")
    with pytest.raises(PermanentCaptureError, match="Malformed JSONL"):
        probe_telemetry_file(malformed, role="auto", partial_retry_budget_left=False)

    arbitrary = tmp_path / "arbitrary.jsonl"
    arbitrary.write_text('{"hello": "world"}\n', encoding="utf-8")
    with pytest.raises(PermanentCaptureError, match="Invalid telemetry object"):
        probe_telemetry_file(arbitrary, role="auto", partial_retry_budget_left=False)

    bare_meta = tmp_path / "bare_meta.jsonl"
    bare_meta.write_text('{"type": "metadata"}\n', encoding="utf-8")
    with pytest.raises(PermanentCaptureError, match="neither valid capture metadata"):
        probe_telemetry_file(bare_meta, role="auto", partial_retry_budget_left=False)

    aborted_meta_only = _write_openplanet_jsonl(tmp_path / "aborted0.jsonl", n_samples=0)
    with pytest.raises(IgnoredCaptureError, match="0 observation sample"):
        probe_telemetry_file(aborted_meta_only, role="auto", partial_retry_budget_left=False)

    aborted_one = _write_openplanet_jsonl(tmp_path / "aborted1.jsonl", n_samples=1)
    with pytest.raises(IgnoredCaptureError, match="1 observation sample"):
        probe_telemetry_file(aborted_one, role="auto", partial_retry_budget_left=False)

    partial = tmp_path / "partial.jsonl"
    partial.write_text('{"type": "metadata", "run_id": "p1"}\n{"t_ms": 0', encoding="utf-8")
    with pytest.raises(TransientReadinessError, match="Incomplete trailing JSONL"):
        probe_telemetry_file(partial, role="auto", partial_retry_budget_left=True)
    with pytest.raises(PermanentCaptureError, match="Malformed JSONL"):
        probe_telemetry_file(partial, role="auto", partial_retry_budget_left=False)


def test_readiness_debounce_partial_line_and_permission_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = LocalRunStore(tmp_path / "home")
    wstore = WatcherStore(store.base_dir)
    watch_dir = tmp_path / "inbox"
    watch_dir.mkdir()
    src = wstore.upsert_source(watch_dir, role="auto")

    target = watch_dir / "live_run.jsonl"
    meta = {
        "type": "metadata",
        "run_id": "live_op_retry",
        "map_uid": "UID_RETRY",
        "ruleset": "standard_no_tas",
    }
    line1 = json.dumps(
        {
            "t_ms": 0,
            "pos": [0.0, 0.5, 0.0],
            "vel": [0.0, 0.0, 30.0],
            "speed_ms": 30.0,
            "steer": 0.0,
            "throttle": 1.0,
            "brake": 0.0,
            "surface": "Asphalt",
        }
    )
    # Truncated trailing JSONL line simulates Openplanet mid-write flush.
    target.write_text(
        json.dumps(meta) + "\n" + line1 + '\n{"t_ms": 17, "pos": [0',
        encoding="utf-8",
    )

    service = TelemetryWatcherService(
        run_store=store,
        watcher_store=wstore,
        settle_seconds=0.02,
        retry_base_seconds=0.01,
        max_transient_retries=4,
    )
    first = service.run_once(wait_for_settle=True)
    assert first["pending"] == 1
    rec1 = wstore.get_receipt(target)
    assert rec1 is not None
    assert rec1.status == "pending_settle"
    assert rec1.attempt_count == 1
    assert rec1.source_id == src.source_id

    # Finish writing complete JSONL file cleanly.
    _write_openplanet_jsonl(target, run_id="live_op_retry", map_uid="UID_RETRY", n_samples=10)
    time.sleep(0.05)

    # Inject one PermissionError (Windows sharing violation) followed by clean read.
    real_open = Path.open
    perm_calls = {"n": 0}

    def _flaky_open(self_path: Path, *args: object, **kwargs: object):  # type: ignore[no-untyped-def]
        if self_path == target and perm_calls["n"] == 0:
            perm_calls["n"] += 1
            raise PermissionError("Locked by Trackmania process")
        return real_open(self_path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", _flaky_open)
    second = service.run_once(wait_for_settle=True)
    assert second["pending"] == 1

    monkeypatch.undo()
    time.sleep(0.05)
    third = service.run_once(wait_for_settle=True)
    assert third["ingested"] == 1

    saved = store.load_run("live_op_retry")
    assert len(saved.observations) == 10
    rec_done = wstore.get_receipt(target)
    assert rec_done is not None and rec_done.status == "ingested"


def test_idempotency_dedup_collision_disambiguation_and_source_deletion(
    tmp_path: Path,
) -> None:
    store = LocalRunStore(tmp_path / "home")
    wstore = WatcherStore(store.base_dir)
    dir_a = tmp_path / "inbox_a"
    dir_b = tmp_path / "inbox_b"
    dir_a.mkdir()
    dir_b.mkdir()
    wstore.upsert_source(dir_a, role="auto")
    wstore.upsert_source(dir_b, role="auto")

    service = TelemetryWatcherService(
        run_store=store,
        watcher_store=wstore,
        settle_seconds=0.01,
    )

    # 1. Pre-existing malformed & aborted captures stay untouched on disk.
    bad = dir_a / "bad.jsonl"
    bad.write_text('{"corrupt":\n', encoding="utf-8")
    short = _write_openplanet_jsonl(dir_a / "short.jsonl", run_id="short_op", n_samples=1)
    good = _write_openplanet_jsonl(dir_a / "run_1.jsonl", run_id="op_shared", n_samples=10)
    csv_a = _write_tmdojo_csv(dir_a / "export.csv", n_samples=8, z_offset=0.0)

    res1 = service.run_once(wait_for_settle=True)
    assert res1["ingested"] == 2
    assert res1["failed"] == 1
    assert res1["ignored"] == 1
    assert bad.exists() and bad.read_text(encoding="utf-8") == '{"corrupt":\n'
    assert short.exists()

    # 2. Restart / rescan is strictly idempotent (zero re-ingest).
    service_restarted = TelemetryWatcherService(
        run_store=store,
        watcher_store=wstore,
        settle_seconds=0.01,
    )
    res2 = service_restarted.run_once(wait_for_settle=True)
    assert res2 == {"ingested": 0, "duplicate": 0, "failed": 0, "ignored": 0, "pending": 0}

    # 3. Byte-identical copy at another path becomes 'duplicate'.
    copy_file = dir_b / "run_1_copy.jsonl"
    copy_file.write_bytes(good.read_bytes())

    # 4. Differing CSV with colliding stem 'export' must NOT overwrite existing run_id="export".
    csv_b = _write_tmdojo_csv(dir_b / "export.csv", n_samples=9, z_offset=12.0)

    res3 = service_restarted.run_once(wait_for_settle=True)
    assert res3["duplicate"] == 1
    assert res3["ingested"] == 1

    dup_rec = wstore.get_receipt(copy_file)
    assert dup_rec is not None
    assert dup_rec.status == "duplicate"
    assert dup_rec.run_id == "op_shared"
    assert dup_rec.duplicate_of_path == str(good.resolve())

    csv_a_rec = wstore.get_receipt(csv_a)
    csv_b_rec = wstore.get_receipt(csv_b)
    assert csv_a_rec is not None and csv_b_rec is not None
    assert csv_a_rec.run_id == "export"
    assert csv_b_rec.run_id is not None and csv_b_rec.run_id.startswith("export_")
    assert len(store.load_run("export").observations) == 8
    assert len(store.load_run(csv_b_rec.run_id).observations) == 9

    # 5. Changed bytes receive a new identity, preserving the original analysis inputs.
    time.sleep(0.02)
    _write_openplanet_jsonl(good, run_id="op_shared", n_samples=14)
    res4 = service_restarted.run_once(wait_for_settle=True)
    assert res4["ingested"] == 1
    assert len(store.load_run("op_shared").observations) == 10

    changed = wstore.get_receipt(good)
    assert changed is not None and changed.run_id != "op_shared"
    assert len(store.load_run(changed.run_id).observations) == 14

    # 6. Deleting source file NEVER deletes run from vektor.db.
    good.unlink()
    service_restarted.run_once(wait_for_settle=True)
    deleted_rec = wstore.get_receipt(good)
    assert deleted_rec is not None and deleted_rec.source_missing is True
    assert len(store.load_run("op_shared").observations) == 10


def test_role_classification_new_only_and_auto_analyze_no_verify(tmp_path: Path) -> None:
    store = LocalRunStore(tmp_path / "home")
    wstore = WatcherStore(store.base_dir)
    suite = generate_synthetic_suite()
    refs = suite["refs"]
    assert isinstance(refs, list)
    for r in refs:
        store.save_run(r)  # type: ignore[arg-type]

    # Verify role="auto" promotes spectated ghosts & --new-only skips pre-existing baseline.
    drop_new_only = tmp_path / "new_only_dir"
    drop_new_only.mkdir()
    preexisting = _write_openplanet_jsonl(
        drop_new_only / "old_ghost.jsonl",
        run_id="op_old_ghost",
        is_spectated_ghost=True,
    )
    wstore.upsert_source(drop_new_only, role="auto", scan_existing=False, auto_analyze=False)

    service_no_backlog = TelemetryWatcherService(
        run_store=store,
        watcher_store=wstore,
        settle_seconds=0.01,
    )
    service_no_backlog.run_once(wait_for_settle=True)
    assert wstore.get_receipt(preexisting) is None

    # Now modify pre-existing or drop a new spectated ghost -> ingested cleanly as reference.
    ghost_new = _write_openplanet_jsonl(
        drop_new_only / "ghost_new.jsonl",
        run_id="op_ghost_ref",
        is_spectated_ghost=True,
    )
    service_no_backlog.run_once(wait_for_settle=True)
    ghost_run = store.load_run("op_ghost_ref")
    assert ghost_run.context.is_reference is True
    assert ghost_run.player_id == "spectated_ghost"
    assert wstore.get_receipt(ghost_new) is not None

    # Auto-analyze on synthetic circuit (with refs) vs unmatched map (skipped_no_refs).
    drop_analyze = tmp_path / "analyze_dir"
    drop_analyze.mkdir()
    wstore.upsert_source(drop_analyze, role="player", auto_analyze=True, scan_existing=True)

    # First unmatched map -> skipped_no_refs cleanly without failing ingestion.
    _write_openplanet_jsonl(
        drop_analyze / "nomatch.jsonl",
        run_id="player_nomatch",
        map_uid="UNSEEN_MAP_UID",
    )

    # Second matched map -> writes Openplanet file on synthetic circuit & runs auto_analyze.
    base_run = suite["baseline_runs"][-1]  # type: ignore[index]
    synth_lines = [
        json.dumps(
            {
                "type": "metadata",
                "run_id": "op_synth_auto",
                "map_uid": base_run.context.map_or_seed,  # type: ignore[union-attr]
                "ruleset": "standard_no_tas",
                "patch": base_run.context.patch,  # type: ignore[union-attr]
                "player_id": "local_player",
            }
        )
    ]
    for o in base_run.observations:
        synth_lines.append(
            json.dumps(
                {
                    "t_ms": o.t_ms,
                    "pos": [o.pos.x, o.pos.y, o.pos.z],
                    "vel": [o.vel.x, o.vel.y, o.vel.z],
                    "speed_ms": o.speed_ms,
                    "steer": o.inputs["steer"],
                    "throttle": o.inputs["throttle"],
                    "brake": o.inputs["brake"],
                    "gear": o.extras.get("gear", 3),
                    "surface": o.extras.get("surface", "asphalt"),
                    "ground_contact": o.extras.get("ground_contact", True),
                }
            )
        )
    matched_file = drop_analyze / "matched_synth.jsonl"
    matched_file.write_text("\n".join(synth_lines) + "\n", encoding="utf-8")

    # Save an active baseline hypothesis first to prove watcher NEVER verifies it automatically.
    store.save_run(base_run)  # type: ignore[arg-type]
    analyze_run_against_references(store, player_run_id=base_run.run_id)  # type: ignore[union-attr]
    before_hyps = {h.hypothesis_id: h.status.value for h in store.list_hypotheses()}
    assert before_hyps

    service_analyze = TelemetryWatcherService(
        run_store=store,
        watcher_store=wstore,
        settle_seconds=0.01,
    )
    service_analyze.run_once(wait_for_settle=True)

    nomatch_rec = wstore.get_receipt(drop_analyze / "nomatch.jsonl")
    assert nomatch_rec is not None
    assert nomatch_rec.status == "ingested"
    assert nomatch_rec.analysis_status == "skipped_no_refs"

    matched_rec = wstore.get_receipt(matched_file)
    assert matched_rec is not None
    assert matched_rec.status == "ingested"
    assert matched_rec.analysis_status == "analyzed"
    assert store.list_attributions("op_synth_auto")

    # Pre-existing hypothesis remains strictly untouched / never auto-verified.
    after_hyps = {h.hypothesis_id: h for h in store.list_hypotheses()}
    for hid, prev_status in before_hyps.items():
        assert after_hyps[hid].status.value == prev_status
        assert after_hyps[hid].followup_run_ids == []


def test_invariant_no_verify_hypothesis_import_or_call_in_watcher_package() -> None:
    watcher_dir = Path("src/vektor/watcher")
    py_files = sorted(watcher_dir.glob("*.py"))
    assert py_files
    for file in py_files:
        source = file.read_text(encoding="utf-8")
        assert "verify_hypothesis_on_runs" not in source
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                assert node.id != "evaluate_hypothesis"


def test_wal_and_watcher_lock_multi_acquire_safety(tmp_path: Path) -> None:
    # Existing populated M1 vektor.db transitions cleanly to WAL without breaking M1 reads.
    store = LocalRunStore(tmp_path / "wal_home")
    suite = generate_synthetic_suite()
    for r in suite["refs"]:  # type: ignore[attr-defined]
        store.save_run(r)  # type: ignore[arg-type]
    base_run = suite["baseline_runs"][0]  # type: ignore[index]
    store.save_run(base_run)  # type: ignore[arg-type]

    assert configure_wal_sqlite(store.db_path) == "wal"
    assert configure_wal_sqlite(store.db_path) == "wal"

    errors: list[Exception] = []

    def _reader() -> None:
        try:
            for _ in range(15):
                runs = store.list_runs()
                assert len(runs) >= 4
        except Exception as exc:
            errors.append(exc)

    def _writer() -> None:
        try:
            for b in suite["baseline_runs"][1:]:  # type: ignore[index]
                store.save_run(b)  # type: ignore[arg-type]
        except Exception as exc:
            errors.append(exc)

    t1 = threading.Thread(target=_reader)
    t2 = threading.Thread(target=_writer)
    t1.start()
    t2.start()
    t1.join(timeout=10.0)
    t2.join(timeout=10.0)
    assert not errors

    # Single-writer advisory lock rejects competing lock acquisition cleanly.
    lock_path = store.base_dir / "watcher.lock"
    l1 = WatcherLock(lock_path, mode="external")
    l2 = WatcherLock(lock_path, mode="embedded")
    assert l1.acquire() is True
    try:
        assert l2.acquire() is False
        owner = WatcherLock.inspect_owner(lock_path)
        assert owner is not None
        assert owner.mode == "external"
    finally:
        l1.release()

    assert l2.acquire() is True
    l2.release()
    assert WatcherLock.inspect_owner(lock_path) is None
