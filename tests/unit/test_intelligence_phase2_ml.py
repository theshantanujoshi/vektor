"""Standalone Phase 2 checks: isolated stores, no user-home state or random CV."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from vektor.intelligence.features import (
    FEATURE_NAMES,
    FeatureExtractor,
    TrainingEligibilityManifest,
)
from vektor.intelligence.models import (
    StatsAndMLEngine,
    conformal_radius,
    ensure_model_tables,
    population_stability_index,
)
from vektor.intelligence.worker import IntelligenceLock, IntelligenceWorkerService


def _fixture_schema(intel: Path, source: Path):
    """Small self-contained input schema, independent of the concurrently built indexer."""
    with sqlite3.connect(intel) as conn:
        conn.executescript("""
            CREATE TABLE intel_runs (
              run_id TEXT PRIMARY KEY, source_digest TEXT, comparability_key TEXT,
              player_id TEXT, created_at TEXT, is_reference INTEGER DEFAULT 0,
              deleted_flag INTEGER DEFAULT 0, curation_status TEXT DEFAULT 'active',
              ml_training_allowed INTEGER DEFAULT 1, session_id TEXT,
              inferred_wall_impact_count INTEGER DEFAULT 1, valid_run INTEGER DEFAULT 0);
            CREATE TABLE intel_segments (
              id TEXT PRIMARY KEY, run_id TEXT, segment_id TEXT, segment_kind TEXT,
              dominant_surface TEXT, entry_speed_kmh REAL, min_speed_kmh REAL,
              exit_speed_kmh REAL, brake_overlap_ms REAL, brake_onset_rel_m REAL,
              apex_abs_lateral_offset_m REAL, throttle_ratio REAL, steer_reversal_rate REAL,
              mean_slip REAL, cum_delta_at_seg_end_ms REAL, s_start_m REAL, s_end_m REAL,
              deficit_ms_median REAL, mean_abs_lateral_offset_m REAL, path_length_m REAL);
            CREATE VIEW v_trainable_runs AS SELECT * FROM intel_runs WHERE
              curation_status='active' AND deleted_flag=0 AND is_reference=0
              AND ml_training_allowed=1;
        """)
        ensure_model_tables(conn)
    with sqlite3.connect(source) as conn:
        conn.executescript("""
            CREATE TABLE runs (run_id TEXT PRIMARY KEY, context_json TEXT,
                               is_reference INTEGER DEFAULT 0, obs_meta_json TEXT DEFAULT '{}');
            CREATE TABLE public_sources (source_id TEXT PRIMARY KEY, origin_url TEXT,
                                        ml_training_allowed INTEGER);
        """)


@pytest.fixture
def stores(tmp_path, monkeypatch):
    # The isolated source fixture deliberately contains no ingestion/attribution tables.
    # Exercise our own eligibility reads while leaving indexing to the Phase 1 suite.
    from vektor.intelligence.indexer import IntelligenceIndexer
    from vektor.watcher import db as watcher_db

    monkeypatch.setattr(IntelligenceIndexer, "reconcile_against_tombstones", lambda self: None)
    monkeypatch.setattr(watcher_db, "default_openplanet_runs_dir", lambda: tmp_path / "openplanet")
    intel, source = tmp_path / "intelligence.db", tmp_path / "vektor.db"
    _fixture_schema(intel, source)
    return intel, source, tmp_path


def _populate(stores, count=90):
    intel, source, _ = stores
    rng = np.random.default_rng(42)
    with sqlite3.connect(intel) as conn, sqlite3.connect(source) as src:
        for i in range(count):
            run = f"run-{i:04d}"
            created = (datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=i)).isoformat()
            conn.execute(
                "INSERT INTO intel_runs (run_id,source_digest,comparability_key,player_id,"
                "created_at,session_id) VALUES (?,?, 'map-a','player',?, 'session')",
                (run, f"digest-{i}", created),
            )
            src.execute("INSERT INTO runs (run_id,context_json) VALUES (?, '{}')", (run,))
            bad = i % 2 == 0
            for segment in range(2):
                brake = float(rng.uniform(0, 100))
                speed = 100 + np.sin(i) * 2
                conn.execute(
                    "INSERT INTO intel_segments VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        f"{run}-{segment}",
                        run,
                        str(segment),
                        "corner",
                        "road",
                        speed,
                        speed - 10,
                        speed + 2,
                        brake,
                        -20.0,
                        0.3,
                        0.9,
                        0.02,
                        0.1 + (0.5 if bad and segment == 0 else 0),
                        4 * brake + rng.normal(0, 1),
                        segment * 60.0,
                        (segment + 1) * 60.0,
                        200.0 if bad and segment == 1 else 0.0,
                        0.3,
                        60.0,
                    ),
                )


@pytest.mark.parametrize("denial", ["intel", "context", "registry", "public_hint", "reference"])
def test_manifest_denies_non_ml(stores, denial):
    _populate(stores, 5)
    intel, source, _ = stores
    context = {}
    with sqlite3.connect(intel) as conn, sqlite3.connect(source) as src:
        if denial == "intel":
            conn.execute("UPDATE intel_runs SET ml_training_allowed=0 WHERE run_id='run-0000'")
        elif denial == "public_hint":
            context = {"source_license": "downloaded-public"}
        elif denial == "reference":
            src.execute("UPDATE runs SET is_reference=1 WHERE run_id='run-0000'")
        else:
            context = {
                "public_policy": {
                    "origin_url": "https://example.test/run",
                    "ml_training_allowed": denial != "context",
                }
            }
            src.execute(
                "INSERT INTO public_sources VALUES ('source-7',?,?)",
                ("https://example.test/run", int(denial != "registry")),
            )
        src.execute(
            "UPDATE runs SET context_json=? WHERE run_id='run-0000'", (json.dumps(context),)
        )
    extractor = FeatureExtractor(intel, source)
    manifest = extractor.manifest()
    assert "run-0000" not in manifest.run_ids
    assert "run-0000" in manifest.excluded_public_ids
    assert manifest.non_ml_count == 0
    assert manifest.manifest_sha256 == extractor.manifest().manifest_sha256
    with pytest.raises(ValueError, match="Non-ML"):
        TrainingEligibilityManifest(("bad",), (), "hash", non_ml_count=1)


def test_manifest_accepts_registered_explicit_permission_and_hashes_policy(stores):
    _populate(stores, 2)
    intel, source, _ = stores
    before = FeatureExtractor(intel, source).manifest()
    with sqlite3.connect(source) as conn:
        conn.execute("INSERT INTO public_sources VALUES ('public-id','https://example.test',1)")
        context = {
            "public_policy": {"origin_url": "https://example.test", "ml_training_allowed": True}
        }
        conn.execute(
            "UPDATE runs SET context_json=? WHERE run_id='run-0000'", (json.dumps(context),)
        )
    after = FeatureExtractor(intel, source).manifest()
    assert before.run_ids == after.run_ids
    assert before.manifest_sha256 != after.manifest_sha256


def test_causal_residuals_and_trajectory_windows(stores):
    _populate(stores, 5)
    intel, source, home = stores
    extractor = FeatureExtractor(intel, source)
    _, before = extractor.extract()
    with sqlite3.connect(intel) as conn:
        conn.execute("UPDATE intel_segments SET entry_speed_kmh=10000 WHERE run_id='run-0004'")
    _, after = extractor.extract()
    assert before[:8] == after[:8]
    path = home / "trajectory.npz"
    np.savez(
        path, pos=np.column_stack((np.arange(101), np.zeros((101, 2)))), speed_ms=np.full(101, 20)
    )
    windows = extractor.trajectory_windows(path, window_m=20)
    assert len(windows) == 81
    assert windows[0]["values"].shape == (21, 4)
    assert windows[0]["values"][0, 3] == 72
    with pytest.raises(ValueError, match="Alignment grid"):
        extractor.trajectory_windows(path, s_grid=[0, 1])


def test_snapshot_holds_lifecycle_lock_for_policy_and_segments(stores, monkeypatch):
    _populate(stores, 5)
    intel, source, home = stores
    from vektor.intelligence.indexer import IntelligenceIndexer
    from vektor.practice.tombstones import is_lifecycle_operation_lock_held

    observed = []
    extractor = FeatureExtractor(intel, source)
    original_manifest = extractor._manifest_locked
    original_extract = extractor._extract_locked

    def reconcile(indexer):
        assert is_lifecycle_operation_lock_held(home)
        observed.append("reconciled")

    def manifest():
        assert is_lifecycle_operation_lock_held(home)
        observed.append("policy")
        return original_manifest()

    def extract(*args):
        assert is_lifecycle_operation_lock_held(home)
        observed.append("segments")
        return original_extract(*args)

    monkeypatch.setattr(IntelligenceIndexer, "reconcile_against_tombstones", reconcile)
    monkeypatch.setattr(extractor, "_manifest_locked", manifest)
    monkeypatch.setattr(extractor, "_extract_locked", extract)
    extractor.extract()
    assert observed == ["reconciled", "segments", "policy"]
    assert not is_lifecycle_operation_lock_held(home)


def test_pending_delete_and_tombstones_fail_closed(stores):
    _populate(stores, 5)
    intel, source, home = stores
    with sqlite3.connect(home / "practice.db") as conn:
        conn.executescript("""
            CREATE TABLE run_curations(run_id TEXT, curation_status TEXT);
            CREATE TABLE pending_deletes(run_id TEXT);
            CREATE TABLE deleted_tombstones(run_id TEXT, status TEXT);
            INSERT INTO run_curations VALUES ('run-0000','excluded');
            INSERT INTO pending_deletes VALUES ('run-0001');
            INSERT INTO deleted_tombstones VALUES ('run-0002','active');
        """)
    manifest, rows = FeatureExtractor(intel, source).extract()
    assert set(manifest.run_ids) == {"run-0003", "run-0004"}
    assert {r["run_id"] for r in rows} == set(manifest.run_ids)


def test_fit_holds_no_lifecycle_or_analytical_writer_lock(stores, monkeypatch):
    _populate(stores, 25)
    intel, source, home = stores
    engine = StatsAndMLEngine(intel, source, home=home)
    from vektor.practice.tombstones import is_lifecycle_operation_lock_held

    original_fit = engine.tier_1c

    def fit(*args, **kwargs):
        assert not is_lifecycle_operation_lock_held(home)
        with sqlite3.connect(intel, timeout=0.01) as other:
            other.execute("BEGIN IMMEDIATE")
            other.rollback()
        return original_fit(*args, **kwargs)

    monkeypatch.setattr(engine, "tier_1c", fit)
    engine.run()


def test_capture_start_during_compute_yields_remaining_tiers(stores, monkeypatch):
    _populate(stores, 25)
    intel, source, home = stores
    engine = StatsAndMLEngine(intel, source, home=home)
    active = False

    def tier_b(*args):
        nonlocal active
        active = True

    def forbidden(*args):
        pytest.fail("Heavy tier ran after capture started")

    monkeypatch.setattr(engine, "tier_1b", tier_b)
    monkeypatch.setattr(engine, "tier_1c", forbidden)
    monkeypatch.setattr(engine, "tier_1d", forbidden)
    worker = IntelligenceWorkerService(engine=engine, capture_active=lambda: active, idle_grace_s=0)
    result = worker.run_once()
    assert result["heavy_deferred"]


def test_cross_map_pool_uses_residual_target(stores):
    _populate(stores, 20)
    intel, source, home = stores
    with sqlite3.connect(intel) as conn:
        conn.execute("UPDATE intel_runs SET comparability_key='map-b' WHERE run_id>='run-0010'")
        for number in range(2, 5):
            conn.execute(
                "INSERT INTO intel_segments SELECT id || ?,run_id,?,segment_kind,"
                "dominant_surface,entry_speed_kmh,min_speed_kmh,exit_speed_kmh,brake_overlap_ms,"
                "brake_onset_rel_m,apex_abs_lateral_offset_m,throttle_ratio,steer_reversal_rate,"
                "mean_slip,cum_delta_at_seg_end_ms,s_start_m,s_end_m,deficit_ms_median,"
                "mean_abs_lateral_offset_m,path_length_m FROM intel_segments WHERE segment_id='0'",
                (str(number), str(number)),
            )
    StatsAndMLEngine(intel, source, home=home).run()
    with sqlite3.connect(intel) as conn:
        models = conn.execute("SELECT comparability_key,model_kind FROM intel_models").fetchall()
    assert len(models) == 1
    assert models[0][0].startswith("pooled:")
    assert models[0][1] == "exit_speed_res"


def test_tier_1a_baselines_and_trend(stores):
    _populate(stores, 10)
    intel, source, home = stores
    engine = StatsAndMLEngine(intel, source, home=home)
    assert engine.run(heavy=False)["heavy_deferred"]
    with sqlite3.connect(intel) as conn:
        assert conn.execute("SELECT COUNT(*) FROM intel_baselines").fetchone()[0] == 18
        metrics, evidence, uncertainty = conn.execute(
            "SELECT metrics_json,evidence_type,uncertainty_json FROM intel_insights "
            "WHERE kind='segment_trend' LIMIT 1"
        ).fetchone()
    assert evidence == "statistical_association"
    assert len(json.loads(metrics)["rolling_dispersion"]) == 10
    assert json.loads(uncertainty)["n_runs"] == 10


def test_tier_1b_anomalies_and_false_impacts(stores):
    _populate(stores, 20)
    intel, source, home = stores
    engine = StatsAndMLEngine(intel, source, home=home)
    _, rows = engine.extractor.extract()
    rows[-1]["brake_overlap_ms"] = 100000.0
    from threadpoolctl import threadpool_limits

    with threadpool_limits(limits=1), sqlite3.connect(intel) as conn:
        engine.tier_1b(conn, rows)
        assert {r[0] for r in conn.execute("SELECT DISTINCT detector FROM intel_anomalies")} == {
            "isolation_forest",
            "robust_mahalanobis",
        }
        assert conn.execute("SELECT MAX(is_anomaly) FROM intel_anomalies").fetchone()[0] == 1
        assert (
            conn.execute("SELECT MAX(false_wall_impact_flag) FROM intel_anomalies").fetchone()[0]
            == 1
        )
        assert (
            conn.execute(
                "SELECT is_anomaly FROM intel_anomalies WHERE run_id=? AND segment_id=? "
                "AND detector='robust_mahalanobis'",
                (rows[-1]["run_id"], rows[-1]["segment_id"]),
            ).fetchone()[0]
            == 1
        )
    assert not engine.false_wall_impact({**rows[0], "mean_abs_lateral_offset_m": None}, np.zeros(9))


@pytest.fixture
def trained(stores):
    _populate(stores)
    intel, source, home = stores
    engine = StatsAndMLEngine(intel, source, home=home)
    engine.run()
    return engine


def test_walk_forward_and_prediction_coverage(trained):
    with sqlite3.connect(trained.intelligence_db) as conn:
        metrics = json.loads(
            conn.execute(
                "SELECT cv_metrics_json FROM intel_models "
                "WHERE model_kind='cum_delta_at_seg_end_ms'"
            ).fetchone()[0]
        )
    assert metrics["walk_forward_mae"][metrics["best_model"]] < metrics["naive_mae"] * 0.3
    assert metrics["calibration_status"] == "calibrated"
    assert metrics["coverage"] >= 0.7  # Empirical temporal diagnostic, not an IID guarantee.
    for fold in metrics["folds"]:
        assert not set(fold["train_run_ids"]) & set(fold["test_run_ids"])
        assert max(fold["train_run_ids"]) < min(fold["test_run_ids"])
    assert metrics["permutation_importance"]["brake_overlap_ms"] > 0


def test_artifact_verified_before_load_and_revoked_policy(trained):
    with sqlite3.connect(trained.intelligence_db) as conn:
        model_id, path, non_ml_count = conn.execute(
            "SELECT model_id,artifact_path,non_ml_count FROM intel_models LIMIT 1"
        ).fetchone()
    assert non_ml_count == 0
    bundle = trained.load_artifact(model_id)
    _, rows = trained.extractor.extract()
    interval = trained.predict_interval(bundle, [[r[k] for k in FEATURE_NAMES] for r in rows[:2]])
    assert interval.shape == (2, 2)
    assert np.all(interval[:, 0] <= interval[:, 1])
    original = Path(path).read_bytes()
    Path(path).write_bytes(original + b"corrupted")
    with pytest.raises(ValueError, match="SHA-256"):
        trained.load_artifact(model_id)
    Path(path).write_bytes(original)
    with sqlite3.connect(trained.extractor.run_db) as conn:
        conn.execute(
            "UPDATE runs SET context_json=? WHERE run_id='run-0000'",
            (json.dumps({"ml_training_allowed": False}),),
        )
    with pytest.raises(ValueError, match="revoked"):
        trained.load_artifact(model_id)


def test_conformal_small_n_and_drift():
    assert np.isinf(conformal_radius([1, 2, 3], alpha=0.1))
    assert conformal_radius(np.arange(1, 10), alpha=0.1) == 9
    with pytest.raises(ValueError):
        conformal_radius([], 0)
    assert population_stability_index(np.zeros(30), np.ones(30)) > 0.2
    assert population_stability_index(np.arange(30), np.arange(30)) == 0


def test_real_store_indexer_snapshot_integration(tmp_path):
    """Exercise reconciliation against the actual source schema without fixture mocks."""
    from vektor.core.schema import (
        CanonicalRun,
        DataSource,
        Provenance,
        RawObservation,
        RunContext,
        RunOutcome,
        SegmentOutcome,
        Vec3,
    )
    from vektor.storage.store import LocalRunStore

    store = LocalRunStore(tmp_path)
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
    for i in range(5):
        run_id = f"integration-{i}"
        observations = [
            RawObservation(
                obs_id=f"{run_id}:{j}",
                run_id=run_id,
                seq=j,
                t_ms=j * 100,
                pos=Vec3(x=j, y=0, z=0),
                vel=Vec3(x=20, y=0, z=0),
                speed_ms=20,
                inputs={"throttle": 1.0},
                provenance=provenance,
            )
            for j in range(3)
        ]
        segment = SegmentOutcome(
            outcome_id=f"o:{run_id}",
            run_id=run_id,
            segment_id="turn",
            segment_kind="corner",
            s_start_m=0,
            s_end_m=2,
            elapsed_ms=200,
            entry_speed_kmh=72,
            min_speed_kmh=72,
            exit_speed_kmh=72,
            path_length_m=2,
            mean_abs_lateral_offset_m=0,
            provenance=provenance,
        )
        store.save_run(
            CanonicalRun(
                run_id=run_id,
                player_id="p",
                context=context,
                observations=observations,
                outcome=RunOutcome(run_id=run_id, total_time_ms=200, segment_outcomes=[segment]),
            )
        )
    engine = StatsAndMLEngine(tmp_path / "intelligence.db", tmp_path / "vektor.db", home=tmp_path)
    report = engine.run(heavy=False)
    assert report["runs"] == 5
    manifest, rows = engine.extractor.extract()
    assert manifest.non_ml_count == 0
    assert len(rows) == 5


def test_tier_1d_upstream_precursor(trained):
    with sqlite3.connect(trained.intelligence_db) as conn:
        metrics = json.loads(
            conn.execute(
                "SELECT metrics_json FROM intel_insights "
                "WHERE kind='upstream_precursor' AND segment_id='1'"
            ).fetchone()[0]
        )
    assert metrics["window_m"] == [-20, 80]
    assert metrics["feature_effects"]["mean_slip"] == pytest.approx(0.5)


def test_tier_1d_reads_spatial_telemetry_motifs(stores):
    _populate(stores, 20)
    intel, source, home = stores
    with sqlite3.connect(source) as src:
        src.execute("ALTER TABLE runs ADD COLUMN obs_npz_path TEXT")
        for i in range(20):
            path = home / f"trajectory-{i}.npz"
            # Even runs have the deliberately poor downstream segment in _populate.
            speed = 15.0 if i % 2 == 0 else 20.0
            np.savez(
                path,
                pos=np.column_stack((np.arange(101), np.zeros((101, 2)))),
                speed_ms=np.full(101, speed),
                s_m=np.arange(101),
            )
            src.execute(
                "UPDATE runs SET obs_npz_path=? WHERE run_id=?", (str(path), f"run-{i:04d}")
            )
    StatsAndMLEngine(intel, source, home=home).run()
    with sqlite3.connect(intel) as conn:
        metrics = json.loads(
            conn.execute(
                "SELECT metrics_json FROM intel_insights "
                "WHERE kind='upstream_precursor' AND segment_id='1'"
            ).fetchone()[0]
        )
    assert metrics["trajectory_runs"] == 20
    assert metrics["trajectory_effects"]["speed_mean"] == pytest.approx(-18.0)


def test_capture_first_and_lock(stores):
    _populate(stores, 5)
    intel, source, home = stores
    engine = StatsAndMLEngine(intel, source, home=home)
    capture = home / "captures"
    capture.mkdir()
    part = capture / "run.jsonl.part"
    part.touch()
    service = IntelligenceWorkerService(engine=engine, watch_sources=[capture], idle_grace_s=0)
    assert service.run_once()["status"] == "capture_deferred"
    assert service.retrain_now()["status"] == "capture_deferred"
    part.unlink()
    assert service.run_once()["status"] == "processed"
    assert service.run_once()["status"] == "unchanged"
    service.capture_active = lambda: True
    assert service.run_once()["status"] == "capture_deferred"
    service.capture_active = lambda: False
    service.capture_sentinel.touch()
    assert service.is_capture_active()
    service.capture_sentinel.unlink()
    first, second = IntelligenceLock(home=home), IntelligenceLock(home=home)
    assert first.acquire()
    assert not second.acquire()
    assert IntelligenceLock.inspect_owner(first.lock_path) is not None
    first.release()
    assert second.acquire()
    second.release()


def test_incremental_gate_and_drift_retrain(trained):
    service = IntelligenceWorkerService(engine=trained, idle_grace_s=0)
    assert not service._needs_training()
    assert not service.should_retrain(100, 14)
    assert service.should_retrain(100, 15)
    assert service.should_retrain(100, 0, drift_exceeded=True)
    # One new extreme run, below the count threshold, triggers PSI drift.
    with (
        sqlite3.connect(trained.intelligence_db) as conn,
        sqlite3.connect(trained.extractor.run_db) as src,
    ):
        conn.execute(
            "INSERT INTO intel_runs SELECT 'new', 'newdigest', comparability_key,player_id,"
            "'2027-01-01T00:00:00+00:00',is_reference,deleted_flag,curation_status,"
            "ml_training_allowed,session_id,inferred_wall_impact_count,valid_run "
            "FROM intel_runs LIMIT 1"
        )
        conn.execute(
            "INSERT INTO intel_segments SELECT 'new-seg', 'new',segment_id,segment_kind,"
            "dominant_surface,entry_speed_kmh,min_speed_kmh,exit_speed_kmh,100000,"
            "brake_onset_rel_m,apex_abs_lateral_offset_m,throttle_ratio,steer_reversal_rate,"
            "mean_slip,cum_delta_at_seg_end_ms,s_start_m,s_end_m,deficit_ms_median,"
            "mean_abs_lateral_offset_m,path_length_m FROM intel_segments LIMIT 1"
        )
        src.execute("INSERT INTO runs (run_id,context_json) VALUES ('new','{}')")
    assert service._needs_training()
    service.reset_models()
    with sqlite3.connect(trained.intelligence_db) as conn:
        assert conn.execute("SELECT MIN(stale) FROM intel_models").fetchone()[0] == 1


def test_stop_timeout_retains_owner(stores):
    _populate(stores, 5)
    intel, source, home = stores
    engine = StatsAndMLEngine(intel, source, home=home)
    entered, release = threading.Event(), threading.Event()

    def blocked(**kwargs):
        entered.set()
        release.wait(5)
        return {}

    engine.run = blocked
    service = IntelligenceWorkerService(engine=engine, idle_grace_s=0)
    assert service.start()
    assert entered.wait(3)
    assert not service.stop(timeout_s=0.01)
    contender = IntelligenceLock(home=home)
    assert not contender.acquire()
    release.set()
    assert service.stop(timeout_s=3)
    assert contender.acquire()
    contender.release()


def test_explicit_capture_roots_do_not_scan_unconfigured_default(stores, monkeypatch):
    intel, source, home = stores
    external = home / "unconfigured-global-source"
    external.mkdir()
    (external / "stale.jsonl.part").touch()
    configured = home / "configured-source"
    configured.mkdir()
    monkeypatch.setattr("vektor.watcher.db.default_openplanet_runs_dir", lambda: external)
    worker = IntelligenceWorkerService(
        engine=StatsAndMLEngine(intel, source, home=home),
        watch_sources=[configured],
        idle_grace_s=0,
    )
    assert not worker.is_capture_active()
    (configured / "live.jsonl.part").touch()
    assert worker.is_capture_active()
