"""Lifecycle, statistical and adversarial tests of the analytical public seams."""

from __future__ import annotations

import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from vektor.core.schema import (
    CanonicalRun,
    DataSource,
    Provenance,
    PublicSourcePolicy,
    RawObservation,
    RunContext,
    RunOutcome,
    SegmentOutcome,
    Vec3,
)
from vektor.intelligence.indexer import IntelligenceIndexer
from vektor.intelligence.query import AnalyticalQueryExecutor
from vektor.intelligence.schema import AnalyticalQueryPlan, ensure_intelligence_schema
from vektor.practice.db import PracticeStore
from vektor.practice.tombstones import TombstoneReadinessError, lifecycle_operation_lock
from vektor.storage.store import LocalRunStore


def _run(run_id: str = "r0", *, number: int = 0, allowed: bool = True) -> CanonicalRun:
    provenance = Provenance(
        source=DataSource.GAME_TELEMETRY, adapter_id="test", adapter_version="1", confidence=1
    )
    context = RunContext(
        game="test",
        game_version="1",
        platform="pc",
        category="race",
        ruleset="standard",
        map_or_seed="map",
    )
    if not allowed:
        context = context.model_copy(
            update={
                "public_policy": PublicSourcePolicy(
                    origin_url="https://example.org/replay",
                    license_name="benchmark-only",
                    ml_training_allowed=False,
                )
            }
        )
    observations = [
        RawObservation(
            obs_id=f"{run_id}:{i}",
            run_id=run_id,
            seq=i,
            t_ms=i * 100,
            pos=Vec3(x=i, y=0, z=number),
            vel=Vec3(x=20 - i, y=0, z=0),
            speed_ms=20 - i,
            inputs={"throttle": 1 - i / 2, "brake": i / 2},
            extras={"mean_slip": i / 10},
            provenance=provenance,
        )
        for i in range(3)
    ]
    segment = SegmentOutcome(
        outcome_id=f"o:{run_id}",
        run_id=run_id,
        segment_id="turn1",
        segment_kind="corner",
        s_start_m=0,
        s_end_m=10,
        elapsed_ms=1000 - 10 * number,
        entry_speed_kmh=70 + (number % 3),
        min_speed_kmh=60,
        exit_speed_kmh=65,
        path_length_m=10,
        mean_abs_lateral_offset_m=0.5,
        provenance=provenance,
        metrics={"brake_overlap_ms": float(number), "throttle_ratio": float(number) / 10},
    )
    return CanonicalRun(
        run_id=run_id,
        player_id="p",
        context=context,
        observations=observations,
        created_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days=number),
        outcome=RunOutcome(
            run_id=run_id, total_time_ms=1000 - number * 10, segment_outcomes=[segment]
        ),
    )


def _practice(base_dir: Path) -> None:
    PracticeStore(base_dir / "practice.db", base_dir=base_dir)


def _curate(base_dir: Path, run_id: str, status: str) -> None:
    with lifecycle_operation_lock(base_dir), sqlite3.connect(base_dir / "practice.db") as conn:
        conn.execute(
            "INSERT OR REPLACE INTO run_curations "
            "(run_id,curation_status,created_at,updated_at) VALUES (?,?,?,?)",
            (run_id, status, "now", "now"),
        )


def _seed_dependents(base_dir: Path, run_id: str) -> None:
    import json

    with sqlite3.connect(base_dir / "intelligence.db") as conn:
        key = conn.execute(
            "SELECT comparability_key FROM intel_runs WHERE run_id=?", (run_id,)
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO intel_models VALUES "
            "('m','test',?,'p','1',NULL,NULL,'hash',?,0,'{}','{}',0,NULL,'now')",
            (key, json.dumps([run_id])),
        )
        conn.execute(
            "INSERT INTO intel_insights VALUES "
            "('i','test',?,'p',NULL,'ml','title','summary','{}',?,'{}','1','now',0)",
            (key, json.dumps([run_id])),
        )
        conn.execute(
            "INSERT INTO intel_anomalies VALUES ('a',?,NULL,?,'p','test',1,0,1,0,'{}','1','now',0)",
            (run_id, key),
        )
        conn.execute(
            "INSERT INTO intel_baselines VALUES "
            "('b',?,'p',NULL,'total_time_ms',1,1,1,1,1,1,'1','now',0)",
            (key,),
        )


def test_incremental_npz_sessions_and_permission(tmp_path: Path) -> None:
    store = LocalRunStore(tmp_path)
    store.save_run(_run())
    store.save_run(_run("public", number=1, allowed=False))
    _practice(tmp_path)
    with sqlite3.connect(tmp_path / "practice.db") as conn:
        conn.execute(
            "INSERT INTO practice_sessions "
            "(session_id,player_id,comparability_key,title,started_at,created_at,updated_at) "
            "VALUES ('s','p',?,'Practice','now','now','now')",
            (_run().context.comparability_key(),),
        )
        conn.execute(
            "INSERT INTO session_runs VALUES ('r0','s',?,'manual','now')",
            (_run().context.comparability_key(),),
        )
    indexer = IntelligenceIndexer(tmp_path)
    assert indexer.sync_incremental().indexed_runs == 2
    assert indexer.sync_incremental().unchanged_runs == 2
    with sqlite3.connect(indexer.db_path) as conn:
        row = conn.execute(
            "SELECT session_title,peak_speed_kmh,max_decel_mps2,mean_slip_all,"
            "sample_count FROM intel_runs WHERE run_id='r0'"
        ).fetchone()
        assert row[:3] == ("Practice", 72, 10)
        assert row[3] == pytest.approx(0.1)
        assert row[4] == 3
        assert conn.execute("SELECT run_id FROM v_trainable_runs").fetchall() == [("r0",)]
        assert conn.execute("SELECT COUNT(*) FROM v_active_segments").fetchone()[0] == 2
    original = _run()
    updated = original.model_copy(
        update={
            "outcome": original.outcome.model_copy(
                update={
                    "segment_outcomes": _run(number=2).outcome.segment_outcomes,
                }
            ),
        }
    )
    store.save_run(updated, analysis_update=True)
    assert indexer.sync_incremental().indexed_runs == 1


@pytest.mark.parametrize("event", ["exclude", "delete", "tombstone", "pending"])
def test_lifecycle_purges_and_invalidates(tmp_path: Path, event: str) -> None:
    store = LocalRunStore(tmp_path)
    store.save_run(_run())
    _practice(tmp_path)
    indexer = IntelligenceIndexer(tmp_path)
    indexer.sync_incremental()
    _seed_dependents(tmp_path, "r0")
    if event == "exclude":
        _curate(tmp_path, "r0", "excluded")
        indexer.handle_run_curated("r0", "excluded")
    elif event == "delete":
        store.delete_run("r0")
        start = time.perf_counter()
        indexer.handle_run_deleted("r0")
        assert (time.perf_counter() - start) < 0.05
    elif event == "tombstone":
        with sqlite3.connect(tmp_path / "practice.db") as conn:
            conn.execute(
                "INSERT INTO deleted_tombstones "
                "(tombstone_id,run_id,comparability_key,deleted_at,created_at) "
                "VALUES ('t','r0','key','now','now')"
            )
    else:
        _curate(tmp_path, "r0", "deleting")
    indexer.reconcile_against_tombstones()
    with sqlite3.connect(indexer.db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM intel_runs").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM intel_segments").fetchone()[0] == 0
        for table in ["intel_models", "intel_insights", "intel_anomalies", "intel_baselines"]:
            assert conn.execute(f"SELECT stale FROM {table}").fetchone()[0] == 1


def test_readiness_fails_closed_even_for_previously_indexed_rows(tmp_path: Path) -> None:
    store = LocalRunStore(tmp_path)
    store.save_run(_run())
    executor = AnalyticalQueryExecutor(tmp_path)
    assert executor.run_readonly_sql("SELECT * FROM v_active_runs").row_count == 1
    sqlite3.connect(tmp_path / "practice.db").close()
    with pytest.raises(TombstoneReadinessError):
        executor.run_readonly_sql("SELECT * FROM v_active_runs")


def test_query_reconciles_curation_and_non_ml_insights(tmp_path: Path) -> None:
    store = LocalRunStore(tmp_path)
    store.save_run(_run(allowed=False))
    _practice(tmp_path)
    executor = AnalyticalQueryExecutor(tmp_path)
    executor.indexer.sync_incremental()
    _seed_dependents(tmp_path, "r0")
    assert executor.run_readonly_sql("SELECT * FROM v_active_insights").rows == []
    assert executor.run_readonly_sql("SELECT * FROM intel_models").rows == []
    _curate(tmp_path, "r0", "excluded")
    assert executor.run_plan(AnalyticalQueryPlan(operation="query_metrics")).rows == []


def test_typed_trend_association_comparison_and_parameterization(tmp_path: Path) -> None:
    store = LocalRunStore(tmp_path)
    for i in range(12):
        store.save_run(_run(f"r{i}", number=i))
    executor = AnalyticalQueryExecutor(tmp_path)
    trend = executor.run_plan(AnalyticalQueryPlan(operation="compute_trend_and_consistency"))
    assert trend.metrics["total_time_ms"]["theil_slope"] == -10
    assert trend.metrics["total_time_ms"]["kendall_tau"] == pytest.approx(-1)
    assert len(trend.metrics["total_time_ms"]["rolling_mad"]) == 12
    association = executor.run_plan(
        AnalyticalQueryPlan(
            operation="compute_variable_associations",
            view="v_active_segments",
            metrics=[],
            variables=["brake_overlap_ms", "elapsed_ms"],
        )
    )
    assert association.evidence_type == "statistical_association"
    assert "causation" in association.disclaimer
    assert association.metrics["coefficient"] == pytest.approx(-1)
    assert "entry_speed_kmh" in association.metrics["controls"]
    compared = executor.run_plan(
        AnalyticalQueryPlan(operation="compare_runs", run_ids=["r0", "r1"])
    )
    assert compared.metrics["total_time_ms"]["range"] == 10
    assert (
        executor.run_plan(
            AnalyticalQueryPlan(operation="query_metrics", filters={"player_id": "p' OR 1=1 --"})
        ).rows
        == []
    )
    with pytest.raises(ValueError):
        executor.run_plan(
            AnalyticalQueryPlan(operation="query_metrics", metrics=["randomblob(100)"])
        )


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM sqlite_master",
        "SELECT * FROM sqlite_schema",
        "ATTACH DATABASE 'x' AS x",
        "SELECT * FROM pragma_table_info('intel_runs')",
        "SELECT randomblob(1000000)",
        "WITH x AS (SELECT * FROM intel_messages) SELECT * FROM x",
        "SELECT 1; DROP TABLE intel_runs",
        "WITH v_active_runs AS (SELECT * FROM intel_runs) SELECT * FROM v_active_runs",
        'WITH "intel_models" AS (SELECT 1) SELECT * FROM intel_models',
        "SELECT * FROM main.intel_models",
        "SELECT load_extension('evil')",
        "VALUES (1)",
        "SELECT * FROM v_active_runs -- comment",
        "SELECT * FROM v_active_runs LIMIT -1",
        "SELECT * FROM v_active_runs LIMIT (100)",
        "SELECT * FROM 'intel_runs'",
        "SELECT * FROM v_active_runs JOIN intel_conversations",
        "SELECT hex(zeroblob(999))",
    ],
)
def test_sql_adversarial_rejection(tmp_path: Path, sql: str) -> None:
    executor = AnalyticalQueryExecutor(tmp_path)
    with pytest.raises(ValueError):
        executor.run_readonly_sql(sql)


def test_sql_ctes_limits_authorizer_and_timeout(tmp_path: Path) -> None:
    store = LocalRunStore(tmp_path)
    for i in range(5):
        store.save_run(_run(f"r{i}", number=i))
    executor = AnalyticalQueryExecutor(tmp_path)
    result = executor.run_readonly_sql(
        "WITH chosen AS (SELECT * FROM v_active_runs) SELECT run_id FROM chosen ORDER BY run_id",
        max_rows=2,
    )
    assert result.rows == [{"run_id": "r0"}, {"run_id": "r1"}]
    assert result.row_count == 2 and result.truncated
    assert executor.run_readonly_sql("SELECT count(*) AS n FROM v_active_segments").rows == [
        {"n": 5}
    ]
    with pytest.raises(TimeoutError):
        executor.run_readonly_sql(
            "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n) SELECT sum(x) FROM n",
            timeout_ms=10,
        )
    # The interrupted connection is disposed; subsequent queries remain usable.
    assert executor.run_readonly_sql("SELECT 1 AS ok").rows == [{"ok": 1}]


def test_archive_corruption_removes_old_mirror_row(tmp_path: Path) -> None:
    store = LocalRunStore(tmp_path)
    store.save_run(_run())
    indexer = IntelligenceIndexer(tmp_path)
    indexer.sync_incremental()
    next((tmp_path / "observations").glob("*.npz")).write_bytes(b"corrupt")
    report = indexer.sync_incremental()
    assert report.deleted_runs == 1 and report.errors


def test_schema_preserves_caller_transaction(tmp_path: Path) -> None:
    with sqlite3.connect(tmp_path / "intelligence.db") as conn:
        conn.execute("BEGIN IMMEDIATE")
        ensure_intelligence_schema(conn)
        assert conn.in_transaction
        conn.rollback()
        assert not conn.execute("SELECT name FROM sqlite_master WHERE name='intel_runs'").fetchall()


def test_readonly_rejects_base_tables_and_stacked_statements(tmp_path: Path) -> None:
    from vektor.intelligence.query import AnalyticalQueryExecutor

    executor = AnalyticalQueryExecutor(tmp_path)
    for sql in ["SELECT * FROM intel_runs", "SELECT 1; SELECT 2", "PRAGMA table_info(intel_runs)"]:
        with pytest.raises(ValueError):
            executor.run_readonly_sql(sql)


def test_nonquery_descending_limit_selects_latest_but_trend_is_chronological(tmp_path):
    store = LocalRunStore(tmp_path)
    for i in range(4):
        store.save_run(_run(f"r{i}", number=i))
    result = AnalyticalQueryExecutor(tmp_path).run_plan(
        AnalyticalQueryPlan(
            operation="compute_trend_and_consistency",
            order_by="created_at",
            descending=True,
            limit=3,
        )
    )
    assert [row["run_id"] for row in result.rows] == ["r3", "r2", "r1"]
    assert result.metrics["total_time_ms"]["theil_slope"] == -10


def test_unchanged_archives_reuse_fingerprint_without_decompression(tmp_path, monkeypatch):
    store = LocalRunStore(tmp_path)
    store.save_run(_run())
    IntelligenceIndexer(tmp_path).sync_incremental()
    import vektor.intelligence.indexer as module

    def unexpected_load(*args, **kwargs):
        raise AssertionError("Unchanged archive decompressed")

    monkeypatch.setattr(module.np, "load", unexpected_load)
    # A fresh indexer instance must reuse the verified persisted fingerprint too.
    assert IntelligenceIndexer(tmp_path).sync_incremental().unchanged_runs == 1


def test_cached_archive_fingerprint_still_matches_new_content_tombstone(tmp_path):
    from vektor.practice.fingerprint import compute_canonical_telemetry_sha256

    store = LocalRunStore(tmp_path)
    run = _run()
    store.save_run(run)
    _practice(tmp_path)
    indexer = IntelligenceIndexer(tmp_path)
    indexer.sync_incremental()
    with sqlite3.connect(tmp_path / "practice.db") as conn:
        conn.execute(
            "INSERT INTO deleted_tombstones "
            "(tombstone_id,run_id,comparability_key,telemetry_sha256,deleted_at,created_at) "
            "VALUES ('other','different',?,?,'now','now')",
            (run.context.comparability_key(), compute_canonical_telemetry_sha256(run)),
        )
    assert indexer.sync_incremental().deleted_runs == 1


def test_indexer_refuses_legacy_context_key_before_publishing_mirror(tmp_path):
    store = LocalRunStore(tmp_path)
    store.save_run(_run())
    indexer = IntelligenceIndexer(tmp_path)
    indexer.sync_incremental()
    with sqlite3.connect(store.db_path) as conn:
        conn.execute("UPDATE runs SET comparability_key='legacy-context-key'")
    with pytest.raises(TombstoneReadinessError, match='[Mm]igrat'):
        AnalyticalQueryExecutor(tmp_path).run_readonly_sql('SELECT * FROM v_active_runs')
