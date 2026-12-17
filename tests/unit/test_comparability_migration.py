"""Case-preserving scope and offline migration regressions."""

import json
import sqlite3

import pytest

from vektor.core.schema import (
    CanonicalRun,
    DataSource,
    Provenance,
    RawObservation,
    RunContext,
    RunOutcome,
    Vec3,
)
from vektor.storage import comparability
from vektor.storage.store import LocalRunStore


def run_for(map_uid="UID_CASE", run_id="one"):
    prov = Provenance(
        source=DataSource.GAME_TELEMETRY, adapter_id="test", adapter_version="1", confidence=1
    )
    return CanonicalRun(
        run_id=run_id,
        player_id="player",
        context=RunContext(
            game="trackmania_2020",
            game_version="1",
            platform="pc",
            category="race",
            ruleset="standard_no_tas",
            map_or_seed=map_uid,
        ),
        observations=[
            RawObservation(
                obs_id=f"{run_id}_{i}",
                run_id=run_id,
                seq=i,
                t_ms=i * 10,
                pos=Vec3(x=0, y=0, z=i),
                vel=Vec3(x=0, y=0, z=1),
                speed_ms=1,
                provenance=prov,
            )
            for i in range(2)
        ],
        outcome=RunOutcome(run_id=run_id, total_time_ms=10),
    )


def legacy_store(path, *runs):
    store = LocalRunStore(path)
    for run in runs:
        store.save_run(run)
    with store._write_tx() as conn:
        for run in runs:
            conn.execute(
                "UPDATE runs SET comparability_key=? WHERE run_id=?",
                (comparability.legacy_comparability_key(run.context), run.run_id),
            )
    return store


def test_map_identifier_case_is_part_of_comparability_identity():
    assert run_for("ABC").context.comparability_key() != run_for("abc").context.comparability_key()


def test_legacy_scope_is_readable_but_live_joins_require_migration(tmp_path):
    run = run_for()
    store = legacy_store(tmp_path, run)
    assert store.load_run(run.run_id) == run
    with pytest.raises(comparability.ComparabilityMigrationRequiredError, match="migration"):
        store.list_runs(comparability_key=run.context.comparability_key())


def test_consensus_copy_migration_rewrites_all_databases_and_keeps_source(tmp_path):
    source = tmp_path / "source"
    run = run_for()
    legacy_store(source, run)
    old = comparability.legacy_comparability_key(run.context)
    new = run.context.comparability_key()
    for name in ("practice.db", "narrator.db", "intelligence.db"):
        with sqlite3.connect(source / name) as conn:
            conn.execute("CREATE TABLE evidence (comparability_key TEXT, payload_json TEXT)")
            conn.execute(
                "INSERT INTO evidence VALUES (?, ?)", (old, json.dumps({"comparability_key": old}))
            )
    (source / "overlay_prefs.json").write_text(
        json.dumps({"pinned_by_map": {"UID_CASE": {"comparability_key": old}}})
    )
    destination = tmp_path / "migrated"
    comparability.migrate_library_copy(source, destination)
    migrated = LocalRunStore(destination)
    assert migrated.list_runs(comparability_key=new) == [run]
    assert migrated.load_run(run.run_id) == run
    for name in ("practice.db", "narrator.db", "intelligence.db"):
        with sqlite3.connect(destination / name) as conn:
            assert conn.execute(
                "SELECT comparability_key,payload_json FROM evidence"
            ).fetchone() == (new, json.dumps({"comparability_key": new}, separators=(",", ":")))
    with sqlite3.connect(source / "vektor.db") as conn:
        assert conn.execute("SELECT comparability_key FROM runs").fetchone()[0] == old
    assert (destination / ".comparability-backup" / "vektor.db").is_file()
    again = tmp_path / "again"
    comparability.migrate_library_copy(destination, again)
    assert LocalRunStore(again).load_run(run.run_id) == run


def test_ambiguous_case_collision_refuses_copy_without_changes(tmp_path):
    source = tmp_path / "source"
    upper = run_for("ABC", "upper")
    lower = run_for("abc", "lower")
    legacy_store(source, upper, lower)
    destination = tmp_path / "migrated"
    with pytest.raises(comparability.ComparabilityMigrationRequiredError, match="[Aa]mbiguous"):
        comparability.migrate_library_copy(source, destination)
    assert not destination.exists()
    assert LocalRunStore(source).load_run(upper.run_id) == upper


def test_migration_refuses_unknown_tombstone_scope_until_operator_maps_it(tmp_path):
    source = tmp_path / "source"
    LocalRunStore(source)
    with sqlite3.connect(source / "practice.db") as conn:
        conn.execute("CREATE TABLE deleted_tombstones (comparability_key TEXT)")
        conn.execute("INSERT INTO deleted_tombstones VALUES ('unknown-legacy-key')")
    with pytest.raises(comparability.ComparabilityMigrationRequiredError, match="mapping"):
        comparability.migrate_library_copy(source, tmp_path / "refused")
    comparability.migrate_library_copy(
        source, tmp_path / "mapped", key_mapping={"unknown-legacy-key": "exact-reviewed-key"}
    )
    with sqlite3.connect(tmp_path / "mapped" / "practice.db") as conn:
        assert (
            conn.execute("SELECT comparability_key FROM deleted_tombstones").fetchone()[0]
            == "exact-reviewed-key"
        )


def test_multidatabase_migration_failure_never_publishes_partial_copy(tmp_path, monkeypatch):
    source = tmp_path / "source"
    legacy_store(source, run_for())
    for name in ("practice.db", "narrator.db"):
        with sqlite3.connect(source / name) as conn:
            conn.execute("CREATE TABLE evidence (comparability_key TEXT)")
    original = comparability._rewrite_database
    calls = []

    def fail_second(*args, **kwargs):
        calls.append(args[0])
        if len(calls) == 2:
            raise RuntimeError("injected second database failure")
        return original(*args, **kwargs)

    monkeypatch.setattr(comparability, "_rewrite_database", fail_second)
    with pytest.raises(RuntimeError, match="second database"):
        comparability.migrate_library_copy(source, tmp_path / "destination")
    assert not (tmp_path / "destination").exists()
    with sqlite3.connect(source / "vektor.db") as conn:
        assert conn.execute("SELECT comparability_key FROM runs").fetchone()[
            0
        ] == comparability.legacy_comparability_key(run_for().context)


def test_incomplete_migration_marker_blocks_live_readiness(tmp_path):
    LocalRunStore(tmp_path)
    (tmp_path / ".comparability-migration-in-progress").write_text("incomplete")
    with pytest.raises(comparability.ComparabilityMigrationRequiredError, match="incomplete"):
        comparability.assert_comparability_ready(tmp_path)


def test_legacy_derived_scope_blocks_live_queries_even_with_updated_run_key(tmp_path):
    run = run_for()
    store = LocalRunStore(tmp_path)
    store.save_run(run)
    with sqlite3.connect(tmp_path / "narrator.db") as conn:
        conn.execute("CREATE TABLE evidence (comparability_key TEXT)")
        conn.execute(
            "INSERT INTO evidence VALUES (?)",
            (comparability.legacy_comparability_key(run.context),),
        )
    with pytest.raises(comparability.ComparabilityMigrationRequiredError, match="migration"):
        comparability.assert_comparability_ready(tmp_path)


def test_empty_legacy_library_with_tombstones_is_not_marked_current(tmp_path):
    store = LocalRunStore(tmp_path)
    with store._write_tx() as conn:
        conn.execute("DELETE FROM storage_meta")
    with sqlite3.connect(tmp_path / "practice.db") as conn:
        conn.execute("CREATE TABLE deleted_tombstones (comparability_key TEXT)")
        conn.execute("INSERT INTO deleted_tombstones VALUES ('unresolved-history')")
    LocalRunStore(tmp_path)
    with pytest.raises(comparability.ComparabilityMigrationRequiredError, match="migration"):
        comparability.assert_comparability_ready(tmp_path)


@pytest.mark.parametrize("location", ["preferences", "payload"])
def test_json_only_legacy_scope_requires_migration(tmp_path, location):
    run = run_for()
    store = LocalRunStore(tmp_path)
    store.save_run(run)
    old = comparability.legacy_comparability_key(run.context)
    if location == "preferences":
        (tmp_path / "overlay_prefs.json").write_text(
            json.dumps({"pinned_by_map": {"UID_CASE": {"comparability_key": old}}})
        )
    else:
        with sqlite3.connect(tmp_path / "narrator.db") as conn:
            conn.execute("CREATE TABLE evidence (payload_json TEXT)")
            conn.execute(
                "INSERT INTO evidence VALUES (?)", (json.dumps({"comparability_key": old}),)
            )
    with pytest.raises(comparability.ComparabilityMigrationRequiredError, match="migration"):
        comparability.assert_comparability_ready(tmp_path)


def test_mapping_chains_rewrite_original_column_and_json_values_once(tmp_path):
    source = tmp_path / "source"
    LocalRunStore(source)
    with sqlite3.connect(source / "practice.db") as conn:
        conn.execute("CREATE TABLE evidence (comparability_key TEXT,payload_json TEXT)")
        conn.executemany(
            "INSERT INTO evidence VALUES (?,?)",
            [(key, json.dumps({"comparability_key": key})) for key in ("A", "B")],
        )
    destination = tmp_path / "destination"
    comparability.migrate_library_copy(source, destination, key_mapping={"A": "B", "B": "C"})
    with sqlite3.connect(destination / "practice.db") as conn:
        assert conn.execute(
            "SELECT comparability_key,payload_json FROM evidence ORDER BY rowid"
        ).fetchall() == [("B", '{"comparability_key":"B"}'), ("C", '{"comparability_key":"C"}')]


def test_legacy_snapshot_owner_is_retained_during_key_migration(tmp_path):
    source = tmp_path / "source"
    run = run_for()
    store = legacy_store(source, run)
    old = comparability.legacy_comparability_key(run.context)
    snap_id = f"snap_{run.run_id}_{old}"
    payload = {"comparability_key": old, "valid_lines": []}
    with store._write_tx() as conn:
        conn.execute(
            "INSERT INTO track_snapshots VALUES (?,?,?,?)",
            (snap_id, old, "[]", json.dumps(payload)),
        )
    destination = tmp_path / "destination"
    comparability.migrate_library_copy(source, destination)
    with sqlite3.connect(destination / "vektor.db") as conn:
        updated = json.loads(conn.execute("SELECT payload_json FROM track_snapshots").fetchone()[0])
    assert updated["owner_run_id"] == run.run_id


def test_migration_refuses_incomplete_source(tmp_path):
    source = tmp_path / "source"
    LocalRunStore(source)
    (source / ".comparability-migration-in-progress").write_text("incomplete")
    with pytest.raises(comparability.ComparabilityMigrationRequiredError, match="incomplete"):
        comparability.migrate_library_copy(source, tmp_path / "destination")
    assert not (tmp_path / "destination").exists()


def test_migration_never_publishes_library_with_unowned_archive(tmp_path):
    source = tmp_path / "source"
    run = run_for()
    store = LocalRunStore(source)
    store.save_run(run)
    outside = tmp_path / "unowned.npz"
    outside.write_bytes(b"foreign")
    with store._write_tx() as conn:
        conn.execute("UPDATE runs SET obs_npz_path=?", (str(outside),))
    with pytest.raises(ValueError, match="archive"):
        comparability.migrate_library_copy(source, tmp_path / "destination")
    assert not (tmp_path / "destination").exists()
    assert outside.read_bytes() == b"foreign"


def test_migration_requires_cohort_reconciliation_before_scope_rewrite(tmp_path):
    source = tmp_path / "source"
    LocalRunStore(source)
    with sqlite3.connect(source / "practice.db") as conn:
        conn.execute("CREATE TABLE hypothesis_cohorts (status_sync TEXT)")
        conn.execute("INSERT INTO hypothesis_cohorts VALUES ('pending_verification')")
    with pytest.raises(comparability.ComparabilityMigrationRequiredError, match="cohort"):
        comparability.migrate_library_copy(source, tmp_path / "refused")
    assert not (tmp_path / "refused").exists()
    with sqlite3.connect(source / "practice.db") as conn:
        conn.execute("UPDATE hypothesis_cohorts SET status_sync='in_sync'")
    comparability.migrate_library_copy(source, tmp_path / "complete")
    assert (tmp_path / "complete" / "vektor.db").exists()
