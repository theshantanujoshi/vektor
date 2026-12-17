"""Unit & concurrency tests for canonical fingerprinting, tombstones, locks, and fences."""

from __future__ import annotations

import csv
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import vektor.pipeline as pipeline_mod
import vektor.practice.tombstones as tombstones_mod
from vektor.adapters.trackmania.synthetic import (
    generate_synthetic_suite,
    simulate_synthetic_run,
)
from vektor.core.schema import HypothesisStatus, Vec3
from vektor.pipeline import (
    RunExcludedError,
    RunLifecycleEligibilityError,
    RunPendingDeletionError,
    analyze_run_against_references,
    ingest_run,
    verify_hypothesis_on_runs,
)
from vektor.practice.fingerprint import (
    DeletedRunTombstoneError,
    compute_canonical_telemetry_sha256,
    compute_file_raw_sha256,
)
from vektor.practice.tombstones import (
    _LOCK_ENTRIES,
    TombstoneReadinessError,
    check_ingestion_tombstone,
    delete_execution_lock,
    ensure_lifecycle_guard_schema,
    ensure_tombstones_schema,
    is_delete_execution_lock_held,
    is_lifecycle_operation_lock_held,
    lifecycle_operation_lock,
    list_excluded_run_ids,
    list_pending_delete_run_ids,
)
from vektor.storage.store import LocalRunStore


def _init_practice_db(base_dir: Path) -> Path:
    db_path = base_dir / "practice.db"
    base_dir.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("BEGIN IMMEDIATE")
        ensure_tombstones_schema(conn)
        ensure_lifecycle_guard_schema(conn)
        conn.execute("COMMIT")
    return db_path


def _insert_tombstone(
    db_path: Path,
    *,
    tombstone_id: str,
    run_id: str,
    comparability_key: str,
    telemetry_sha256: str | None,
    raw_file_sha256: str | None = None,
    status: str = "active",
    created_at: str = "2026-01-01T00:00:00+00:00",
    reason: str = "deleted_by_operator",
) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO deleted_tombstones (
                tombstone_id, run_id, comparability_key, telemetry_sha256, raw_file_sha256,
                source_paths_json, reason, deleted_at, status, created_at
            ) VALUES (?, ?, ?, ?, ?, '[]', ?, ?, ?, ?)
            """,
            (
                tombstone_id,
                run_id,
                comparability_key,
                telemetry_sha256,
                raw_file_sha256,
                reason,
                created_at,
                status,
                created_at,
            ),
        )


def _mark_deleting(base_dir: Path, run_id: str, tombstone_id: str = "tomb_1") -> None:
    db_path = base_dir / "practice.db"
    now = "2026-01-01T00:00:00+00:00"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO pending_deletes (
                run_id, tombstone_id, stage, force_delete, delete_source_file,
                source_paths_json, pre_delete_snapshot_json, created_at, updated_at
            ) VALUES (?, ?, 'recorded', 0, 0, '[]', '{}', ?, ?)
            """,
            (run_id, tombstone_id, now, now),
        )
        conn.execute(
            """
            INSERT OR REPLACE INTO run_curations (
                run_id, curation_status, reason, created_at, updated_at
            ) VALUES (?, 'deleting', 'test', ?, ?)
            """,
            (run_id, now, now),
        )


def _mark_excluded(base_dir: Path, run_id: str, reason: str = "outlier") -> None:
    db_path = base_dir / "practice.db"
    now = "2026-01-01T00:00:00+00:00"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO run_curations (
                run_id, curation_status, reason, created_at, updated_at
            ) VALUES (?, 'excluded', ?, ?, ?)
            """,
            (run_id, reason, now, now),
        )


def _write_equivalent_telemetry_formats(
    tmp_path: Path,
    *,
    run_id: str = "fmt_run_1",
    map_uid: str = "UID_TEST_MAP",
) -> tuple[Path, Path, Path]:
    frames = [
        {
            "t_ms": 0,
            "pos": [0.0, 0.5, 0.0],
            "vel": [0.0, 0.0, 25.0],
            "speed_ms": 25.0,
            "heading": [0.0, 0.0, 1.0],
            "up": [0.0, 1.0, 0.0],
            "steer": 0.0,
            "throttle": 1.0,
            "brake": 0.0,
            "gear": 2,
            "rpm": 6500.0,
            "fl_slip": 0.02,
            "fr_slip": 0.02,
            "rl_slip": 0.01,
            "rr_slip": 0.01,
            "fl_surface": "Asphalt",
            "ground_contact": True,
        },
        {
            "t_ms": 17,
            "pos": [0.0, 0.5, 0.425],
            "vel": [0.0, 0.0, 25.5],
            "speed_ms": 25.5,
            "heading": [0.0, 0.0, 1.0],
            "up": [0.0, 1.0, 0.0],
            "steer": 0.35,
            "throttle": 1.0,
            "brake": 1.0,
            "gear": 2,
            "rpm": 6600.0,
            "fl_slip": 0.24,
            "fr_slip": 0.26,
            "rl_slip": 0.2,
            "rr_slip": 0.22,
            "fl_surface": "DirtRoad",
            "ground_contact": True,
        },
        {
            "t_ms": 50,
            "pos": [0.25, 0.5, 1.25],
            "vel": [0.5, 0.0, 24.0],
            "speed_ms": 24.0,
            "heading": [0.02, 0.0, 0.9998],
            "up": [0.0, 1.0, 0.0],
            "steer": -0.15,
            "throttle": 0.0,
            "brake": 1.0,
            "gear": 2,
            "rpm": 6000.0,
            "fl_slip": 0.05,
            "fr_slip": 0.05,
            "rl_slip": 0.04,
            "rr_slip": 0.04,
            "fl_surface": "Asphalt",
            "ground_contact": True,
        },
    ]

    jsonl_path = tmp_path / "capture.jsonl"
    meta = {
        "type": "metadata",
        "run_id": run_id,
        "map_uid": map_uid,
        "map_name": "Test Track",
        "player_id": "p_one",
        "game_version": "2026.1.0",
        "ruleset": "standard_no_tas",
    }
    jsonl_path.write_text(
        "\n".join([json.dumps(meta), *(json.dumps(f) for f in frames)]) + "\n",
        encoding="utf-8",
    )

    csv_path = tmp_path / "capture.csv"
    headers = [
        "currentRaceTime",
        "position.x",
        "position.y",
        "position.z",
        "velocity.x",
        "velocity.y",
        "velocity.z",
        "speed",
        "inputSteer",
        "gasAndBrake",
        "engineRpm",
        "engineCurGear",
        "up.x",
        "up.y",
        "up.z",
        "dir.x",
        "dir.y",
        "dir.z",
        "fLGroundContactMaterial",
        "fLSlipCoef",
        "fRGroundContactMaterial",
        "fRSlipCoef",
        "rLGroundContactMaterial",
        "rLSlipCoef",
        "rRGroundContactMaterial",
        "rRSlipCoef",
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(headers)
        for f in frames:
            throttle = float(f["throttle"])
            brake = float(f["brake"])
            gas_and_brake = (1 if throttle > 0 else 0) + (2 if brake > 0 else 0)
            writer.writerow(
                [
                    f["t_ms"],
                    *f["pos"],
                    *f["vel"],
                    f["speed_ms"],
                    f["steer"],
                    gas_and_brake,
                    f["rpm"],
                    f["gear"],
                    *f["up"],
                    *f["heading"],
                    f["fl_surface"],
                    f["fl_slip"],
                    f["fl_surface"],
                    f["fr_slip"],
                    f["fl_surface"],
                    f["rl_slip"],
                    f["fl_surface"],
                    f["rr_slip"],
                ]
            )

    json_path = tmp_path / "capture.json"
    json_payload = {
        "map_uid": map_uid,
        "map_name": "Different Cosmetic Name",
        "run_id": f"{run_id}_json",
        "ruleset": "standard_no_tas",
        "samples": [
            {
                "currentRaceTime": f["t_ms"],
                "position": {"x": f["pos"][0], "y": f["pos"][1], "z": f["pos"][2]},
                "velocity": {"x": f["vel"][0], "y": f["vel"][1], "z": f["vel"][2]},
                "speed": f["speed_ms"],
                "inputSteer": f["steer"],
                "gasAndBrake": (1 if f["throttle"] > 0 else 0) + (2 if f["brake"] > 0 else 0),
                "engineCurGear": f["gear"],
                "engineRpm": f["rpm"],
                "up": {"x": f["up"][0], "y": f["up"][1], "z": f["up"][2]},
                "dir": {"x": f["heading"][0], "y": f["heading"][1], "z": f["heading"][2]},
                "fLGroundContactMaterial": f["fl_surface"],
                "mean_slip": (f["fl_slip"] + f["fr_slip"] + f["rl_slip"] + f["rr_slip"]) / 4.0,
            }
            for f in frames
        ],
    }
    json_path.write_text(json.dumps(json_payload), encoding="utf-8")
    return jsonl_path, csv_path, json_path


def test_canonical_hash_invariant_across_formats_ids_and_reload(tmp_path: Path) -> None:
    jsonl_path, csv_path, json_path = _write_equivalent_telemetry_formats(tmp_path)
    store = LocalRunStore(tmp_path / "home")

    r_jsonl = ingest_run(store, jsonl_path, player_id="p_alpha", is_reference=False, run_id="r1")
    r_reloaded = store.load_run("r1")
    r_csv = ingest_run(
        store,
        csv_path,
        player_id="p_beta",
        is_reference=True,
        run_id="r2",
        context_overrides={"map_or_seed": "ANOTHER_MAP", "ruleset": "tas"},
    )
    r_json = ingest_run(
        store,
        json_path,
        player_id="p_gamma",
        is_reference=True,
        run_id="r3",
        context_overrides={"patch": "2026_09", "map_name": "Renamed"},
    )

    h_jsonl = compute_canonical_telemetry_sha256(r_jsonl)
    h_reload = compute_canonical_telemetry_sha256(r_reloaded)
    h_csv = compute_canonical_telemetry_sha256(r_csv)
    h_json = compute_canonical_telemetry_sha256(r_json)
    assert len({h_jsonl, h_reload, h_csv, h_json}) == 1

    # Bool vs int discrimination, -0.0 normalization, and 6-decimal rounding.
    neg_zero_obs = r_jsonl.observations[0].model_copy(
        update={
            "pos": Vec3(x=-0.0, y=0.5000004, z=0.0),
            "extras": {**r_jsonl.observations[0].extras, "flag": True},
        }
    )
    pos_zero_obs = r_jsonl.observations[0].model_copy(
        update={
            "pos": Vec3(x=0.0, y=0.5000001, z=0.0),
            "extras": {**r_jsonl.observations[0].extras, "flag": True},
        }
    )
    int_flag_obs = r_jsonl.observations[0].model_copy(
        update={
            "pos": Vec3(x=0.0, y=0.5, z=0.0),
            "extras": {**r_jsonl.observations[0].extras, "flag": 1},
        }
    )
    r_nz = r_jsonl.model_copy(update={"observations": [neg_zero_obs, *r_jsonl.observations[1:]]})
    r_pz = r_jsonl.model_copy(update={"observations": [pos_zero_obs, *r_jsonl.observations[1:]]})
    r_int = r_jsonl.model_copy(update={"observations": [int_flag_obs, *r_jsonl.observations[1:]]})
    assert compute_canonical_telemetry_sha256(r_nz) == compute_canonical_telemetry_sha256(r_pz)
    assert compute_canonical_telemetry_sha256(r_pz) != compute_canonical_telemetry_sha256(r_int)

    nan_obs = r_jsonl.observations[0].model_copy(update={"speed_ms": float("nan")})
    with pytest.raises(ValueError, match="Non-finite"):
        compute_canonical_telemetry_sha256(
            r_jsonl.model_copy(update={"observations": [nan_obs, *r_jsonl.observations[1:]]})
        )


def test_tombstone_blocks_same_comp_key_and_global_run_id_allows_different_map(
    tmp_path: Path,
) -> None:
    jsonl_path, csv_path, json_path = _write_equivalent_telemetry_formats(tmp_path)
    home = tmp_path / "home"
    store = LocalRunStore(home)

    # Ingest once temporarily to extract canonical hash & comparability key cleanly.
    temp_store = LocalRunStore(tmp_path / "temp_extract")
    sample = ingest_run(temp_store, jsonl_path, run_id="tomb_run_1")
    comp_key = sample.context.comparability_key()
    t_sha = compute_canonical_telemetry_sha256(sample)

    db_path = _init_practice_db(home)
    _insert_tombstone(
        db_path,
        tombstone_id="tomb_active_1",
        run_id="tomb_run_1",
        comparability_key=comp_key,
        telemetry_sha256=t_sha,
    )

    # Same telemetry under JSONL / CSV / JSON / --ref / --run-id override on same comp_key blocks.
    with pytest.raises(DeletedRunTombstoneError) as exc_info:
        ingest_run(store, jsonl_path, run_id="renamed_jsonl")
    assert exc_info.value.matched_by == "telemetry_sha256"

    with pytest.raises(DeletedRunTombstoneError) as exc_csv:
        ingest_run(
            store,
            csv_path,
            is_reference=True,
            run_id="renamed_csv",
            context_overrides={"map_or_seed": "UID_TEST_MAP", "ruleset": "standard_no_tas"},
        )
    assert exc_csv.value.matched_by == "telemetry_sha256"

    with pytest.raises(DeletedRunTombstoneError) as exc_json:
        ingest_run(store, json_path, run_id="renamed_json")
    assert exc_json.value.matched_by == "telemetry_sha256"

    # Different comparability_key succeeds with identical telemetry!
    ok_other_map = ingest_run(
        store,
        jsonl_path,
        run_id="other_map_run",
        context_overrides={"map_or_seed": "UID_DIFFERENT_MAP"},
    )
    assert ok_other_map.run_id == "other_map_run"

    # Global run_id match still blocks even under a different map/ruleset.
    with pytest.raises(DeletedRunTombstoneError) as exc_gid:
        ingest_run(
            store,
            jsonl_path,
            run_id="tomb_run_1",
            context_overrides={"map_or_seed": "UID_DIFFERENT_MAP"},
        )
    assert exc_gid.value.matched_by == "run_id"

    # A 'restored' tombstone must NOT block ingestion.
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE deleted_tombstones SET status = 'restored' WHERE tombstone_id = ?",
            ("tomb_active_1",),
        )
    unblocked = ingest_run(store, jsonl_path, run_id="reallowed_run")
    assert unblocked.run_id == "reallowed_run"


def test_lazy_raw_file_hashing_and_legacy_fallback_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    jsonl_path, _, _ = _write_equivalent_telemetry_formats(tmp_path)
    home = tmp_path / "home"
    store = LocalRunStore(home)
    db_path = _init_practice_db(home)

    # Normal ingestion with non-null telemetry_sha256 never invokes compute_file_raw_sha256.
    sample = ingest_run(LocalRunStore(tmp_path / "probe"), jsonl_path, run_id="probe_1")
    comp_key = sample.context.comparability_key()
    _insert_tombstone(
        db_path,
        tombstone_id="tomb_other_run",
        run_id="other_deleted_id",
        comparability_key=comp_key,
        telemetry_sha256="0" * 64,
    )

    raw_calls = 0
    real_raw = compute_file_raw_sha256

    def _spy_raw(p: Path) -> str:
        nonlocal raw_calls
        raw_calls += 1
        return real_raw(p)

    monkeypatch.setattr(tombstones_mod, "compute_file_raw_sha256", _spy_raw)
    ingest_run(store, jsonl_path, run_id="normal_ok")
    assert raw_calls == 0

    # Legacy corrupt-NPZ tombstone with (telemetry_sha256=None, raw_file_sha256=...) hashes raw.
    raw_digest = real_raw(jsonl_path)
    _insert_tombstone(
        db_path,
        tombstone_id="tomb_legacy_raw",
        run_id="legacy_corrupt_1",
        comparability_key=comp_key,
        telemetry_sha256=None,
        raw_file_sha256=raw_digest,
    )
    with pytest.raises(DeletedRunTombstoneError) as exc_leg:
        ingest_run(store, jsonl_path, run_id="renamed_legacy_reupload")
    assert exc_leg.value.matched_by == "raw_file_sha256"
    assert raw_calls == 1

    # Identical raw bytes under a different comparability_key must still succeed.
    other_map = ingest_run(
        store,
        jsonl_path,
        run_id="other_map_same_bytes",
        context_overrides={"map_or_seed": "UID_ANOTHER_MAP"},
    )
    assert other_map.run_id == "other_map_same_bytes"


def test_unrecoverable_null_null_legacy_tombstone_and_deterministic_ordering(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    jsonl_path, _, _ = _write_equivalent_telemetry_formats(tmp_path)
    home = tmp_path / "home"
    store = LocalRunStore(home)
    db_path = _init_practice_db(home)

    sample = ingest_run(LocalRunStore(tmp_path / "probe"), jsonl_path, run_id="p")
    comp_key = sample.context.comparability_key()
    t_sha = compute_canonical_telemetry_sha256(sample)

    # (NULL, NULL) tombstone must ONLY match global run_id, never arbitrary runs in comp_key.
    _insert_tombstone(
        db_path,
        tombstone_id="tomb_null_null",
        run_id="orphan_legacy_id",
        comparability_key=comp_key,
        telemetry_sha256=None,
        raw_file_sha256=None,
    )
    raw_calls = 0
    monkeypatch.setattr(
        tombstones_mod,
        "compute_file_raw_sha256",
        lambda _p: (_ for _ in ()).throw(AssertionError("Should not hash raw bytes")),
    )
    assert raw_calls == 0

    ok_run = ingest_run(store, jsonl_path, run_id="unrelated_fresh_run")
    assert ok_run.run_id == "unrelated_fresh_run"

    with pytest.raises(DeletedRunTombstoneError) as exc_orphan:
        ingest_run(store, jsonl_path, run_id="orphan_legacy_id")
    assert exc_orphan.value.matched_by == "run_id"

    # Duplicate active tombstones resolve deterministically (created_at ASC, tombstone_id ASC).
    _insert_tombstone(
        db_path,
        tombstone_id="tomb_b_later_ts",
        run_id="dup_1",
        comparability_key=comp_key,
        telemetry_sha256=t_sha,
        created_at="2026-02-01T00:00:00+00:00",
    )
    _insert_tombstone(
        db_path,
        tombstone_id="tomb_c_tie_id",
        run_id="dup_2",
        comparability_key=comp_key,
        telemetry_sha256=t_sha,
        created_at="2026-01-15T00:00:00+00:00",
    )
    _insert_tombstone(
        db_path,
        tombstone_id="tomb_a_tie_id",
        run_id="dup_3",
        comparability_key=comp_key,
        telemetry_sha256=t_sha,
        created_at="2026-01-15T00:00:00+00:00",
    )
    match = check_ingestion_tombstone(home, ok_run, None)
    assert match is not None
    assert match.tombstone_id == "tomb_a_tie_id"


def test_tombstone_checks_fail_closed_on_uninitialized_practice_db(tmp_path: Path) -> None:
    jsonl_path, _, _ = _write_equivalent_telemetry_formats(tmp_path)
    home = tmp_path / "home"
    sample = ingest_run(LocalRunStore(tmp_path / "probe"), jsonl_path, run_id="pre_m4_ok")

    # Pre-M4 (no practice.db on disk) cleanly skips/returns empty.
    assert not (home / "practice.db").exists()
    assert check_ingestion_tombstone(home, sample, jsonl_path) is None
    assert list_pending_delete_run_ids(home) == set()
    assert list_excluded_run_ids(home) == set()

    # Partial/uninitialized 0-byte or missing-table practice.db MUST fail closed.
    home.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(home / "practice.db") as conn:
        conn.execute("CREATE TABLE unrelated (id INTEGER PRIMARY KEY)")

    with pytest.raises(TombstoneReadinessError):
        check_ingestion_tombstone(home, sample, jsonl_path)
    with pytest.raises(TombstoneReadinessError):
        list_pending_delete_run_ids(home)
    with pytest.raises(TombstoneReadinessError):
        list_excluded_run_ids(home)


def test_lock_registry_guard_single_deadline_timeout_and_dag_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock_home = tmp_path / "locks"
    _LOCK_ENTRIES.clear()

    # Simultaneous first-time callers must share a single RLock/entry and serialize.
    barrier = threading.Barrier(4)
    active_count = 0
    max_active = 0
    count_guard = threading.Lock()

    def _worker() -> None:
        nonlocal active_count, max_active
        barrier.wait(timeout=5)
        with lifecycle_operation_lock(lock_home, timeout_s=5.0):
            with count_guard:
                active_count += 1
                max_active = max(max_active, active_count)
            time.sleep(0.02)
            with count_guard:
                active_count -= 1

    threads = [threading.Thread(target=_worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert max_active == 1

    # Single absolute deadline bounds BOTH RLock wait + OS lock polling under timeout_s.
    original_os_lock = tombstones_mod._open_and_lock_os_file

    def _always_busy_os(*_args, **kwargs):  # type: ignore[no-untyped-def]
        deadline = float(kwargs["deadline"])
        # Pretend OS check blocks until remaining deadline is reached.
        rem = max(0.0, deadline - time.monotonic())
        if rem > 0:
            time.sleep(rem)
        raise TimeoutError("Timed out at shared deadline")

    monkeypatch.setattr(tombstones_mod, "_open_and_lock_os_file", _always_busy_os)
    holder_ready = threading.Event()
    release_holder = threading.Event()

    def _hold_rlock() -> None:
        key = ("lifecycle", str(lock_home.resolve() / ".practice_lifecycle.lock").lower())
        entry = _LOCK_ENTRIES[key]
        entry.rlock.acquire()
        holder_ready.set()
        release_holder.wait(timeout=5)
        entry.rlock.release()

    t_hold = threading.Thread(target=_hold_rlock)
    t_hold.start()
    assert holder_ready.wait(timeout=2)
    threading.Timer(0.10, release_holder.set).start()
    t0 = time.monotonic()
    with pytest.raises(TimeoutError), lifecycle_operation_lock(lock_home, timeout_s=0.22):
        pass
    elapsed = time.monotonic() - t0
    t_hold.join(timeout=2)
    # Combined waits (~0.10s thread + ~0.12s OS) finish near timeout_s=0.22s, not 2*0.22s.
    assert elapsed < 0.35
    monkeypatch.setattr(tombstones_mod, "_open_and_lock_os_file", original_os_lock)

    # Exceptions inside lock cleanly release handle/depth; DAG forbids delete_exec inside lifecycle.
    with (
        pytest.raises(RuntimeError, match="Lock ordering violation"),
        lifecycle_operation_lock(lock_home),
        delete_execution_lock(lock_home),
    ):
        pass
    with lifecycle_operation_lock(lock_home, timeout_s=0.2):
        pass


def test_cross_process_lifecycle_lock_and_abrupt_kill_release(tmp_path: Path) -> None:
    lock_home = tmp_path / "xproc_home"
    lock_home.mkdir(parents=True, exist_ok=True)
    events_log = tmp_path / "events.log"
    src_root = str(Path(__file__).resolve().parents[2] / "src")
    env = {**os.environ, "PYTHONPATH": src_root}

    worker_script = "\n".join(
        [
            "import pathlib, sys, time",
            "from vektor.practice.tombstones import lifecycle_operation_lock",
            "home = pathlib.Path(sys.argv[1])",
            "log = pathlib.Path(sys.argv[2])",
            "name = sys.argv[3]",
            "hold = float(sys.argv[4])",
            "timeout_s = float(sys.argv[5])",
            "with lifecycle_operation_lock(home, timeout_s=timeout_s):",
            "    with log.open('a', encoding='utf-8') as f:",
            "        f.write(f'{name}:start\\n')",
            "    print(f'{name}:LOCKED', flush=True)",
            "    time.sleep(hold)",
            "    with log.open('a', encoding='utf-8') as f:",
            "        f.write(f'{name}:end\\n')",
        ]
    )

    p1 = subprocess.Popen(
        [sys.executable, "-c", worker_script, str(lock_home), str(events_log), "p1", "0.25", "5"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    assert p1.stdout is not None
    assert p1.stdout.readline().strip() == "p1:LOCKED"

    p2 = subprocess.Popen(
        [sys.executable, "-c", worker_script, str(lock_home), str(events_log), "p2", "0.05", "5"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    out1, err1 = p1.communicate(timeout=10)
    out2, err2 = p2.communicate(timeout=10)
    assert p1.returncode == 0, err1
    assert p2.returncode == 0, err2
    lines = events_log.read_text(encoding="utf-8").splitlines()
    assert lines == ["p1:start", "p1:end", "p2:start", "p2:end"], (out1, out2, lines)

    # Part B: abrupt OS termination (proc.kill()) releases kernel byte-range lock immediately.
    killer_script = "\n".join(
        [
            "import pathlib, sys, time",
            "from vektor.practice.tombstones import lifecycle_operation_lock",
            "with lifecycle_operation_lock(pathlib.Path(sys.argv[1]), timeout_s=5.0):",
            "    print('READY_TO_DIE', flush=True)",
            "    time.sleep(60)",
        ]
    )
    victim = subprocess.Popen(
        [sys.executable, "-c", killer_script, str(lock_home)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    assert victim.stdout is not None
    assert victim.stdout.readline().strip() == "READY_TO_DIE"
    victim.kill()
    victim.wait(timeout=5)

    acquirer = subprocess.run(
        [sys.executable, "-c", worker_script, str(lock_home), str(events_log), "p3", "0.01", "2.0"],
        capture_output=True,
        text=True,
        env=env,
        timeout=10,
        check=False,
    )
    assert acquirer.returncode == 0, acquirer.stderr


def test_analyze_concurrency_races_and_explicit_vs_auto_error_distinction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    suite = generate_synthetic_suite()
    refs = suite["refs"]  # type: ignore[index]
    base_runs = suite["baseline_runs"]  # type: ignore[index]

    # Case 1: Mid-alignment Stage 0 deletion + Barrier(2) race aborts with zero DB writes.
    home1 = tmp_path / "case1"
    store1 = LocalRunStore(home1)
    _init_practice_db(home1)
    for r in refs:
        store1.save_run(r)
    target1 = base_runs[0]
    store1.save_run(target1)

    entered_align = threading.Event()
    release_align = threading.Event()
    orig_align = pipeline_mod.align_run_to_track

    def _paused_align(run, track):
        entered_align.set()
        assert release_align.wait(timeout=5)
        return orig_align(run, track)

    monkeypatch.setattr(pipeline_mod, "align_run_to_track", _paused_align)
    errors: list[Exception] = []

    def _run_analyze() -> None:
        try:
            analyze_run_against_references(
                store1, player_run_id=target1.run_id, reference_run_ids=[refs[0].run_id]
            )
        except Exception as exc:
            errors.append(exc)

    t_ana = threading.Thread(target=_run_analyze)
    t_ana.start()
    assert entered_align.wait(timeout=5)
    with lifecycle_operation_lock(home1):
        _mark_deleting(home1, refs[0].run_id)
    release_align.set()
    t_ana.join(timeout=5)
    monkeypatch.setattr(pipeline_mod, "align_run_to_track", orig_align)

    assert len(errors) == 1 and isinstance(errors[0], RunPendingDeletionError)
    assert store1.list_attributions(target1.run_id) == []
    assert store1.list_hypotheses() == []

    # Barrier(2) free race: Stage 0 vs analyze cleanly serializes.
    home_b = tmp_path / "barrier_race"
    store_b = LocalRunStore(home_b)
    _init_practice_db(home_b)
    store_b.save_run(refs[0])
    store_b.save_run(target1)
    barrier = threading.Barrier(2)
    b_results: dict[str, object] = {}

    def _b_analyze() -> None:
        barrier.wait(timeout=5)
        try:
            _, hyps = analyze_run_against_references(
                store_b, player_run_id=target1.run_id, reference_run_ids=[refs[0].run_id]
            )
            b_results["analyze"] = ("ok", len(hyps))
        except RunPendingDeletionError:
            b_results["analyze"] = ("rejected", 0)

    def _b_stage0() -> None:
        barrier.wait(timeout=5)
        with lifecycle_operation_lock(home_b):
            cited = store_b.list_attributions(target1.run_id)
            _mark_deleting(home_b, refs[0].run_id)
            b_results["stage0"] = len(cited)

    t1 = threading.Thread(target=_b_analyze)
    t2 = threading.Thread(target=_b_stage0)
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)
    if b_results["analyze"][0] == "rejected":  # type: ignore[index]
        assert store_b.list_attributions(target1.run_id) == []
    else:
        assert store_b.list_attributions(target1.run_id)

    # Case 2: Mid-alignment ref demotion, player exclusion & history promotion abort cleanly.
    home2 = tmp_path / "case2"
    store2 = LocalRunStore(home2)
    _init_practice_db(home2)
    store2.save_run(refs[0])
    store2.save_run(refs[1])
    store2.save_run(base_runs[0])
    store2.save_run(base_runs[1])

    for mutation_kind, expected_exc, expected_code in (
        ("exclude_player", RunExcludedError, None),
        ("demote_ref", RunLifecycleEligibilityError, "REFERENCE_ELIGIBILITY_CHANGED"),
        ("promote_history", RunLifecycleEligibilityError, "BASELINE_ELIGIBILITY_CHANGED"),
    ):
        entered_align.clear()
        release_align.clear()
        monkeypatch.setattr(pipeline_mod, "align_run_to_track", _paused_align)
        captured: list[Exception] = []

        def _call(out: list[Exception] = captured) -> None:
            try:
                analyze_run_against_references(
                    store2,
                    player_run_id=base_runs[1].run_id,
                    reference_run_ids=[refs[0].run_id],
                )
            except Exception as exc:
                out.append(exc)

        thr = threading.Thread(target=_call)
        thr.start()
        assert entered_align.wait(timeout=5)
        if mutation_kind == "exclude_player":
            with lifecycle_operation_lock(home2):
                _mark_excluded(home2, base_runs[1].run_id)
        elif mutation_kind == "demote_ref":
            # Direct public storage call without caller-side lock wrapper!
            store2.set_run_reference(refs[0].run_id, False)
        else:
            store2.set_run_reference(base_runs[0].run_id, True)
        release_align.set()
        thr.join(timeout=5)
        monkeypatch.setattr(pipeline_mod, "align_run_to_track", orig_align)

        assert len(captured) == 1 and isinstance(captured[0], expected_exc)
        if expected_code is not None:
            assert captured[0].code == expected_code  # type: ignore[attr-defined]
        assert store2.list_attributions(base_runs[1].run_id) == []
        # Restore state cleanly for next subcase.
        with sqlite3.connect(home2 / "practice.db") as conn:
            conn.execute("DELETE FROM run_curations")
        store2.set_run_reference(refs[0].run_id, True)
        store2.set_run_reference(base_runs[0].run_id, False)

    # Case 3: Explicit pending/excluded vs auto-filtered reference distinction.
    _mark_deleting(home2, refs[0].run_id)
    with pytest.raises(RunPendingDeletionError):
        analyze_run_against_references(
            store2, player_run_id=base_runs[1].run_id, reference_run_ids=[refs[0].run_id]
        )

    _mark_deleting(home2, refs[1].run_id, tombstone_id="tomb_2")
    with pytest.raises(ValueError, match="No comparable reference runs found"):
        analyze_run_against_references(store2, player_run_id=base_runs[1].run_id)

    with sqlite3.connect(home2 / "practice.db") as conn:
        conn.execute("DELETE FROM pending_deletes WHERE run_id = ?", (refs[0].run_id,))
        conn.execute("DELETE FROM run_curations WHERE run_id = ?", (refs[0].run_id,))
    _mark_excluded(home2, base_runs[0].run_id)
    with pytest.raises(RunExcludedError):
        analyze_run_against_references(
            store2, player_run_id=base_runs[0].run_id, reference_run_ids=[refs[0].run_id]
        )


def test_verify_hypothesis_paused_basis_and_run_overwrite_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    suite = generate_synthetic_suite()
    refs = suite["refs"]  # type: ignore[index]
    base_runs = suite["baseline_runs"]  # type: ignore[index]
    complied_runs = suite["complied_runs"]  # type: ignore[index]

    home = tmp_path / "verify_basis"
    store = LocalRunStore(home)
    _init_practice_db(home)
    for r in [*refs, *base_runs, *complied_runs]:
        store.save_run(r)

    _, hyps = analyze_run_against_references(
        store,
        player_run_id=base_runs[-1].run_id,
        reference_run_ids=[r.run_id for r in refs],
    )
    target_hyp = store.transition_hypothesis_status(hyps[0].hypothesis_id, HypothesisStatus.TESTING)
    follow_ids = [c.run_id for c in complied_runs]

    entered_eval = threading.Event()
    release_eval = threading.Event()
    orig_eval = pipeline_mod.evaluate_hypothesis

    def _paused_eval(hyp, b_outs, f_outs):
        entered_eval.set()
        assert release_eval.wait(timeout=5)
        return orig_eval(hyp, b_outs, f_outs)

    # Subcase A: Hypothesis verification definition changes while status stays TESTING.
    monkeypatch.setattr(pipeline_mod, "evaluate_hypothesis", _paused_eval)
    errs: list[Exception] = []

    def _verify() -> None:
        try:
            verify_hypothesis_on_runs(
                store,
                hypothesis_id=target_hyp.hypothesis_id,
                followup_run_ids=follow_ids,
                require_active_followups=True,
            )
        except Exception as exc:
            errs.append(exc)

    t_v = threading.Thread(target=_verify)
    t_v.start()
    assert entered_eval.wait(timeout=5)
    # Direct public store.save_hypothesis() without manual caller lifecycle lock!
    mutated_pred = target_hyp.target_predicates[0].model_copy(
        update={"target_low": target_hyp.target_predicates[0].target_low + 1.0}
    )
    store.save_hypothesis(
        target_hyp.model_copy(
            update={
                "target_predicates": [mutated_pred, *target_hyp.target_predicates[1:]],
                "expected_gain_ms_low": target_hyp.expected_gain_ms_low + 50.0,
            }
        )
    )
    release_eval.set()
    t_v.join(timeout=5)
    monkeypatch.setattr(pipeline_mod, "evaluate_hypothesis", orig_eval)

    assert len(errs) == 1 and isinstance(errs[0], RunLifecycleEligibilityError)
    assert errs[0].code == "HYPOTHESIS_STATE_CHANGED"
    live_h = store.load_hypothesis(target_hyp.hypothesis_id)
    assert live_h.status == HypothesisStatus.TESTING
    assert live_h.followup_run_ids == []

    # Subcase B: Public replacement is rejected before it can alter evidence.
    entered_eval.clear()
    release_eval.clear()
    errs.clear()
    monkeypatch.setattr(pipeline_mod, "evaluate_hypothesis", _paused_eval)
    t_v2 = threading.Thread(target=_verify)
    t_v2.start()
    assert entered_eval.wait(timeout=5)
    # Direct public store.save_run() without manual caller lifecycle lock!
    mutated_follow = simulate_synthetic_run(
        suite["spec"],  # type: ignore[arg-type]
        run_id=follow_ids[0],
        player_id=complied_runs[0].player_id,
        scenario="baseline_overbrake",
        seed=777,
        is_reference=False,
    )
    from vektor.storage.store import RunIdentityConflictError

    with pytest.raises(RunIdentityConflictError):
        store.save_run(mutated_follow)
    # Keep the defensive verification-basis check exercised for an out-of-band
    # SQLite edit, which intentionally bypasses the public immutable store API.
    with sqlite3.connect(store.db_path) as conn:
        conn.execute(
            "UPDATE runs SET outcome_json=?, total_time_ms=? WHERE run_id=?",
            (
                mutated_follow.outcome.model_dump_json(),
                mutated_follow.outcome.total_time_ms,
                mutated_follow.run_id,
            ),
        )
    release_eval.set()
    t_v2.join(timeout=5)
    monkeypatch.setattr(pipeline_mod, "evaluate_hypothesis", orig_eval)

    assert len(errs) == 1 and isinstance(errs[0], RunLifecycleEligibilityError)
    assert errs[0].code == "HYPOTHESIS_STATE_CHANGED"
    assert store.load_hypothesis(target_hyp.hypothesis_id).status == HypothesisStatus.TESTING

    # Subcase C: Candidate promoted to reference triggers dedicated CANDIDATE_PROMOTED_TO_REFERENCE.
    store.set_run_reference(follow_ids[0], True)
    with pytest.raises(RunLifecycleEligibilityError) as exc_ref:
        verify_hypothesis_on_runs(
            store,
            hypothesis_id=target_hyp.hypothesis_id,
            followup_run_ids=follow_ids,
            require_active_followups=True,
        )
    assert exc_ref.value.code == "CANDIDATE_PROMOTED_TO_REFERENCE"
    store.set_run_reference(follow_ids[0], False)

    # Subcase D: Pending-delete cited reference rejects cleanly.
    _mark_deleting(home, refs[0].run_id)
    with pytest.raises(RunPendingDeletionError):
        verify_hypothesis_on_runs(
            store,
            hypothesis_id=target_hyp.hypothesis_id,
            followup_run_ids=follow_ids,
        )


def test_ingest_run_and_stage0_deletion_race_serialization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    jsonl_path, _, _ = _write_equivalent_telemetry_formats(tmp_path)
    sample_probe = ingest_run(LocalRunStore(tmp_path / "probe"), jsonl_path, run_id="race_run")
    comp_key = sample_probe.context.comparability_key()
    t_sha = compute_canonical_telemetry_sha256(sample_probe)

    # Case A: Stage 0 deletion commits while ingest_run pauses before lifecycle lock -> blocked.
    home_a = tmp_path / "case_a"
    store_a = LocalRunStore(home_a)
    db_a = _init_practice_db(home_a)
    entered_hash = threading.Event()
    release_hash = threading.Event()
    orig_sha = pipeline_mod.compute_canonical_telemetry_sha256

    def _paused_sha(run):
        digest = orig_sha(run)
        entered_hash.set()
        assert release_hash.wait(timeout=5)
        return digest

    monkeypatch.setattr(pipeline_mod, "compute_canonical_telemetry_sha256", _paused_sha)
    ingest_err: list[Exception] = []

    def _do_ingest_a() -> None:
        try:
            ingest_run(store_a, jsonl_path, run_id="race_run")
        except Exception as exc:
            ingest_err.append(exc)

    t_in = threading.Thread(target=_do_ingest_a)
    t_in.start()
    assert entered_hash.wait(timeout=5)
    with lifecycle_operation_lock(home_a):
        _insert_tombstone(
            db_a,
            tombstone_id="t_race_a",
            run_id="race_run",
            comparability_key=comp_key,
            telemetry_sha256=t_sha,
        )
        _mark_deleting(home_a, "race_run", tombstone_id="t_race_a")
    release_hash.set()
    t_in.join(timeout=5)
    monkeypatch.setattr(pipeline_mod, "compute_canonical_telemetry_sha256", orig_sha)

    assert len(ingest_err) == 1 and isinstance(ingest_err[0], DeletedRunTombstoneError)
    assert store_a.list_runs() == []
    assert list(store_a.obs_dir.glob("*.npz")) == []

    # Case B: Ingest wins first -> Stage 0 + delete removes saved run cleanly (no resurrection).
    home_b = tmp_path / "case_b"
    store_b = LocalRunStore(home_b)
    db_b = _init_practice_db(home_b)
    ingest_done = threading.Event()

    def _stage0_and_cleanup() -> None:
        assert ingest_done.wait(timeout=5)
        with delete_execution_lock(home_b):
            with lifecycle_operation_lock(home_b):
                _insert_tombstone(
                    db_b,
                    tombstone_id="t_race_b",
                    run_id="race_run",
                    comparability_key=comp_key,
                    telemetry_sha256=t_sha,
                )
                _mark_deleting(home_b, "race_run", tombstone_id="t_race_b")
            rep = store_b._delete_run_staged_recovery("race_run")
            if rep.obs_npz_path:
                Path(rep.obs_npz_path).unlink(missing_ok=True)
            with sqlite3.connect(db_b) as conn:
                conn.execute("DELETE FROM pending_deletes WHERE run_id = ?", ("race_run",))
                conn.execute("DELETE FROM run_curations WHERE run_id = ?", ("race_run",))

    t_del = threading.Thread(target=_stage0_and_cleanup)
    t_del.start()
    saved_b = ingest_run(store_b, jsonl_path, run_id="race_run")
    assert saved_b.run_id == "race_run"
    ingest_done.set()
    t_del.join(timeout=5)

    assert store_b.list_runs() == []
    assert list(store_b.obs_dir.glob("*.npz")) == []
    with pytest.raises(DeletedRunTombstoneError):
        ingest_run(store_b, jsonl_path, run_id="race_run_reupload")
    assert store_b.list_runs() == []
    assert list(store_b.obs_dir.glob("*.npz")) == []

    # Case C: Barrier(2) free race between ingest_run and Stage 0 + cleanup leaves consistent state.
    home_c = tmp_path / "case_c"
    store_c = LocalRunStore(home_c)
    db_c = _init_practice_db(home_c)
    barrier = threading.Barrier(2)
    outcomes: dict[str, str] = {}

    def _c_ingest() -> None:
        barrier.wait(timeout=5)
        try:
            ingest_run(store_c, jsonl_path, run_id="barrier_run")
            outcomes["ingest"] = "saved"
        except DeletedRunTombstoneError:
            outcomes["ingest"] = "blocked"

    def _c_delete() -> None:
        barrier.wait(timeout=5)
        with delete_execution_lock(home_c):
            with lifecycle_operation_lock(home_c):
                _insert_tombstone(
                    db_c,
                    tombstone_id="t_race_c",
                    run_id="barrier_run",
                    comparability_key=comp_key,
                    telemetry_sha256=t_sha,
                )
                _mark_deleting(home_c, "barrier_run", tombstone_id="t_race_c")
            rep = store_c._delete_run_staged_recovery("barrier_run")
            if rep.obs_npz_path:
                Path(rep.obs_npz_path).unlink(missing_ok=True)
            with sqlite3.connect(db_c) as conn:
                conn.execute("DELETE FROM pending_deletes WHERE run_id = ?", ("barrier_run",))
                conn.execute("DELETE FROM run_curations WHERE run_id = ?", ("barrier_run",))

    tc1 = threading.Thread(target=_c_ingest)
    tc2 = threading.Thread(target=_c_delete)
    tc1.start()
    tc2.start()
    tc1.join(timeout=10)
    tc2.join(timeout=10)
    assert outcomes["ingest"] in ("saved", "blocked")
    assert store_c.list_runs() == []
    assert list(store_c.obs_dir.glob("*.npz")) == []
    with pytest.raises(DeletedRunTombstoneError):
        ingest_run(store_c, jsonl_path, run_id="barrier_reup")


def test_staged_recovery_full_lock_order_current_thread_and_outbox_recheck(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    suite = generate_synthetic_suite()
    target = suite["baseline_runs"][0]  # type: ignore[index]
    home = tmp_path / "recovery_home"
    store = LocalRunStore(home)
    db_path = _init_practice_db(home)
    store.save_run(target)

    # Precondition 1: Cannot call without holding delete_execution_lock.
    with pytest.raises(RuntimeError, match="delete_execution_lock"):
        store._delete_run_staged_recovery(target.run_id)

    # Precondition 2: Cannot call when a DIFFERENT thread holds delete_execution_lock.
    other_holding = threading.Event()
    release_other = threading.Event()
    cross_err: list[tuple[bool, Exception | None]] = []

    def _other_thread_holds() -> None:
        with delete_execution_lock(home):
            assert is_delete_execution_lock_held(home) is True
            other_holding.set()
            assert release_other.wait(timeout=5)

    t_other = threading.Thread(target=_other_thread_holds)
    t_other.start()
    assert other_holding.wait(timeout=5)
    held_here = is_delete_execution_lock_held(home)
    try:
        store._delete_run_staged_recovery(target.run_id)
        cross_err.append((held_here, None))
    except Exception as exc:
        cross_err.append((held_here, exc))
    finally:
        release_other.set()
        t_other.join(timeout=5)
    assert cross_err[0][0] is False
    assert isinstance(cross_err[0][1], RuntimeError)

    # Precondition 3: Cannot call even with delete_execution_lock if no pending_deletes row.
    with delete_execution_lock(home), pytest.raises(RuntimeError, match="pending_deletes"):
        store._delete_run_staged_recovery(target.run_id)

    # Precondition 4: Outbox disappears between early check and authoritative lock recheck.
    _mark_deleting(home, target.run_id, tombstone_id="t_rec_1")
    import vektor.storage.store as store_mod

    real_outbox_fn = store_mod.is_run_pending_delete_outbox
    calls = 0

    def _vanishing_outbox(bd: Path, rid: str) -> bool:
        nonlocal calls
        calls += 1
        res = real_outbox_fn(bd, rid)
        if calls == 1:
            # Remove outbox row before authoritative recheck inside lifecycle_operation_lock.
            with sqlite3.connect(db_path) as conn:
                conn.execute("DELETE FROM pending_deletes WHERE run_id = ?", (rid,))
        return res

    monkeypatch.setattr(store_mod, "is_run_pending_delete_outbox", _vanishing_outbox)
    with delete_execution_lock(home), pytest.raises(RuntimeError, match="outbox disappeared"):
        store._delete_run_staged_recovery(target.run_id)
    assert calls == 2
    assert store.load_run(target.run_id).run_id == target.run_id
    monkeypatch.setattr(store_mod, "is_run_pending_delete_outbox", real_outbox_fn)

    # Happy path enforces full order: delete_execution_lock -> lifecycle_operation_lock -> TX.
    _mark_deleting(home, target.run_id, tombstone_id="t_rec_2")
    lock_states_in_tx: list[tuple[bool, bool]] = []
    orig_exec_del = store._execute_delete_run_tx

    def _spy_exec(conn, rid: str, *, force: bool = False):
        lock_states_in_tx.append(
            (is_delete_execution_lock_held(home), is_lifecycle_operation_lock_held(home))
        )
        return orig_exec_del(conn, rid, force=force)

    monkeypatch.setattr(store, "_execute_delete_run_tx", _spy_exec)
    with delete_execution_lock(home):
        rep = store._delete_run_staged_recovery(target.run_id)
    assert rep.deleted is True
    assert lock_states_in_tx == [(True, True)]
    assert is_delete_execution_lock_held(home) is False
    assert is_lifecycle_operation_lock_held(home) is False


def test_verify_hypothesis_hook_ordering_and_lock_lifetime(tmp_path: Path) -> None:
    suite = generate_synthetic_suite()
    refs = suite["refs"]  # type: ignore[index]
    base_runs = suite["baseline_runs"]  # type: ignore[index]
    complied_runs = suite["complied_runs"]  # type: ignore[index]

    home = tmp_path / "hook_home"
    store = LocalRunStore(home)
    _init_practice_db(home)
    for r in [*refs, *base_runs, *complied_runs]:
        store.save_run(r)

    _, hyps = analyze_run_against_references(
        store,
        player_run_id=base_runs[-1].run_id,
        reference_run_ids=[r.run_id for r in refs],
    )
    h1 = store.transition_hypothesis_status(hyps[0].hypothesis_id, HypothesisStatus.TESTING)
    follow_ids = [c.run_id for c in complied_runs]

    # Case 1: pre_save_hook aborts -> skips save_hypothesis and post_save_hook, releases lock.
    events: list[tuple[str, bool]] = []

    def _abort_pre(_s, _h, _f) -> None:
        events.append(("pre", is_lifecycle_operation_lock_held(home)))
        raise RuntimeError("abort_pre")

    def _never_post(_s, _h) -> None:
        events.append(("post", is_lifecycle_operation_lock_held(home)))

    with pytest.raises(RuntimeError, match="abort_pre"):
        verify_hypothesis_on_runs(
            store,
            hypothesis_id=h1.hypothesis_id,
            followup_run_ids=follow_ids,
            pre_save_hook=_abort_pre,
            post_save_hook=_never_post,
        )
    assert events == [("pre", True)]
    assert store.load_hypothesis(h1.hypothesis_id).status == HypothesisStatus.TESTING
    assert is_lifecycle_operation_lock_held(home) is False

    # Case 2: Exception inside store.save_hypothesis -> skips post_save_hook, releases lock.
    events.clear()
    orig_save_hyp = store.save_hypothesis

    def _boom_save(h):
        events.append(("save", is_lifecycle_operation_lock_held(home)))
        raise sqlite3.OperationalError("simulated_db_failure")

    store.save_hypothesis = _boom_save  # type: ignore[method-assign]
    with pytest.raises(sqlite3.OperationalError, match="simulated_db_failure"):
        verify_hypothesis_on_runs(
            store,
            hypothesis_id=h1.hypothesis_id,
            followup_run_ids=follow_ids,
            pre_save_hook=lambda _s, _h, _f: events.append(
                ("pre", is_lifecycle_operation_lock_held(home))
            ),
            post_save_hook=_never_post,
        )
    store.save_hypothesis = orig_save_hyp  # type: ignore[method-assign]
    assert events == [("pre", True), ("save", True)]
    assert store.load_hypothesis(h1.hypothesis_id).status == HypothesisStatus.TESTING
    assert is_lifecycle_operation_lock_held(home) is False
    with lifecycle_operation_lock(home, timeout_s=0.1):
        pass

    # Case 3: Normal verification -> exact hook order while lock held, cleanly released on return.
    events.clear()

    def _ok_pre(_s, _h, _f) -> None:
        events.append(("pre", is_lifecycle_operation_lock_held(home)))

    def _ok_post(_s, _h) -> None:
        events.append(("post", is_lifecycle_operation_lock_held(home)))

    verdict = verify_hypothesis_on_runs(
        store,
        hypothesis_id=h1.hypothesis_id,
        followup_run_ids=follow_ids,
        pre_save_hook=_ok_pre,
        post_save_hook=_ok_post,
    )
    assert verdict.status == HypothesisStatus.SUPPORTED
    assert events == [("pre", True), ("post", True)]
    assert is_lifecycle_operation_lock_held(home) is False
    with lifecycle_operation_lock(home, timeout_s=0.1):
        pass


@pytest.mark.parametrize("format_name", ["jsonl", "csv"])
def test_legacy_deleted_fingerprint_blocks_new_parser_and_format(
    tmp_path: Path, format_name: str
) -> None:
    from vektor.practice.fingerprint import compute_legacy_canonical_telemetry_sha256
    from vektor.storage.comparability import legacy_comparability_key

    jsonl_path, csv_path, _ = _write_equivalent_telemetry_formats(tmp_path)
    lines = [json.loads(line) for line in jsonl_path.read_text().splitlines()]
    for frame in lines[1:]:
        frame["t_ms"] += 25
    lines[-1].update({"completed": True, "finish_time_ms": 100})
    jsonl_path.write_text("\n".join(json.dumps(line) for line in lines) + "\n")
    with csv_path.open(newline="") as handle:
        csv_rows = list(csv.reader(handle))
    csv_rows[0].extend(["completed", "finish_time_ms"])
    for row in csv_rows[1:]:
        row[0] = str(float(row[0]) + 25)
        row.extend(["", ""])
    csv_rows[-1][-2:] = ["true", "100"]
    with csv_path.open("w", newline="") as handle:
        csv.writer(handle).writerows(csv_rows)
    source = ingest_run(LocalRunStore(tmp_path / "probe"), jsonl_path, run_id="original-probe")
    assert source.observations[0].t_ms == 25
    legacy_sha = compute_legacy_canonical_telemetry_sha256(source)
    assert legacy_sha != compute_canonical_telemetry_sha256(source)
    home = tmp_path / "home"
    db = _init_practice_db(home)
    _insert_tombstone(
        db,
        tombstone_id="old-tomb",
        run_id="deleted-original",
        comparability_key=legacy_comparability_key(source.context),
        telemetry_sha256=legacy_sha,
        raw_file_sha256="0" * 64,
    )
    path = jsonl_path if format_name == "jsonl" else csv_path
    with pytest.raises(DeletedRunTombstoneError) as caught:
        ingest_run(
            LocalRunStore(home),
            path,
            run_id="new-name",
            context_overrides={
                "map_or_seed": source.context.map_or_seed,
                "ruleset": source.context.ruleset,
            },
        )
    assert caught.value.matched_by == "telemetry_sha256"
