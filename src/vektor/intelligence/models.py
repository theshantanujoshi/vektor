"""CPU-only statistical diagnostics and chronologically evaluated classical ML."""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import uuid
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import joblib
import numpy as np
from scipy.stats import kendalltau, theilslopes
from sklearn.covariance import MinCovDet
from sklearn.ensemble import HistGradientBoostingRegressor, IsolationForest
from sklearn.inspection import permutation_importance
from sklearn.linear_model import ElasticNet, Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import RobustScaler
from threadpoolctl import threadpool_limits

from vektor.intelligence.features import FEATURE_NAMES, FeatureExtractor
from vektor.practice.tombstones import lifecycle_operation_lock

VERSION = "phase2-v1"


def ensure_model_tables(conn: sqlite3.Connection) -> None:
    """Use the shared versioned schema; safe to call repeatedly."""
    from vektor.intelligence.schema import ensure_intelligence_schema

    ensure_intelligence_schema(conn)


def _json(value) -> str:
    return json.dumps(value, sort_keys=True, allow_nan=False)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _summary(values) -> dict:
    x = np.asarray(values, dtype=float)
    median = float(np.median(x))
    q25, q75 = np.quantile(x, [0.25, 0.75])
    return {
        "median": median,
        "mad": float(np.median(abs(x - median))),
        "iqr": float(q75 - q25),
        "q25": float(q25),
        "q75": float(q75),
    }


def conformal_radius(errors, alpha: float = 0.1) -> float:
    """Finite sample quantile. Infinite means insufficient calibration, never clip rank."""
    if not 0 < alpha < 1:
        raise ValueError("alpha must lie in (0, 1)")
    errors = np.sort(np.asarray(errors, dtype=float))
    rank = math.ceil((len(errors) + 1) * (1 - alpha))
    return float(errors[rank - 1]) if 0 < rank <= len(errors) else math.inf


def population_stability_index(reference, current) -> float:
    reference, current = np.asarray(reference), np.asarray(current)
    if not len(reference) or not len(current):
        return 0.0
    cuts = np.unique(np.quantile(reference, np.linspace(0, 1, 11)))
    if len(cuts) < 2:
        # Constant baselines still need to detect a shifted population.
        center = float(reference[0])
        cuts = np.array([center - 1e-6, center + 1e-6])
    bins = np.r_[-np.inf, cuts, np.inf]
    p = np.maximum(np.histogram(reference, bins)[0] / len(reference), 1e-6)
    q = np.maximum(np.histogram(current, bins)[0] / len(current), 1e-6)
    return float(np.sum((q - p) * np.log(q / p)))


class StatsAndMLEngine:
    """Persist diagnostics only. Never mutates coaching hypotheses or source stores."""

    def __init__(self, intelligence_db: Path, run_db: Path, *, home: Path | None = None):
        self.intelligence_db = Path(intelligence_db)
        self.extractor = FeatureExtractor(self.intelligence_db, run_db)
        self.home = Path(home or os.environ.get("VEKTOR_HOME", Path.home() / ".vektor"))
        self.artifact_dir = self.home / "intelligence_models"
        self.intelligence_db.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.intelligence_db) as conn:
            ensure_model_tables(conn)

    def _insight(self, conn, rows, kind, metrics, *, segment_id=None, evidence=None):
        first = rows[0]
        key = (kind, first["comparability_key"], first["player_id"], segment_id)
        identity = hashlib.sha256(_json(key).encode()).hexdigest()
        conn.execute(
            "INSERT OR REPLACE INTO intel_insights "
            "(insight_id,kind,comparability_key,player_id,segment_id,evidence_type,title,summary,"
            "metrics_json,supporting_run_ids_json,uncertainty_json,model_version,created_at,stale) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,0)",
            (
                identity,
                kind,
                first["comparability_key"],
                first["player_id"],
                segment_id,
                evidence or "trend_diagnostic",
                kind.replace("_", " "),
                "Observational diagnostic; association does not establish causation.",
                _json(metrics),
                _json(sorted({r["run_id"] for r in rows})),
                _json(
                    {
                        "n_runs": len({r["run_id"] for r in rows}),
                        "method": kind,
                        "causal_claim": False,
                    }
                ),
                VERSION,
                _now(),
            ),
        )

    def tier_1a(self, conn, rows):
        groups = {}
        for row in rows:
            groups.setdefault(row["segment_id"], []).append(row)
        for segment, items in groups.items():
            for feature in FEATURE_NAMES:
                values = [r[feature] for r in items]
                stats = _summary(values)
                key = (items[0]["comparability_key"], items[0]["player_id"], segment, feature)
                conn.execute(
                    "INSERT OR REPLACE INTO intel_baselines "
                    "(baseline_id,comparability_key,player_id,segment_id,metric_key,sample_count,"
                    "median_val,mad_val,iqr_val,q25_val,q75_val,model_version,updated_at,stale) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,0)",
                    (
                        hashlib.sha256(_json(key).encode()).hexdigest(),
                        *key,
                        len(values),
                        stats["median"],
                        stats["mad"],
                        stats["iqr"],
                        stats["q25"],
                        stats["q75"],
                        VERSION,
                        _now(),
                    ),
                )
            y = np.array([float(r.get("cum_delta_at_seg_end_ms") or 0) for r in items])
            x = np.arange(len(items))
            tau, p = kendalltau(x, y)
            slope, intercept, low, high = theilslopes(y, x)
            rolling = [_summary(y[max(0, i - 4) : i + 1]) for i in range(len(y))]
            metrics = {
                "kendall_tau": float(tau) if np.isfinite(tau) else None,
                "p_value": float(p) if np.isfinite(p) else None,
                "slope": float(slope),
                "slope_interval": [float(low), float(high)],
                "intercept": float(intercept),
                "rolling_dispersion": rolling,
            }
            self._insight(
                conn,
                items,
                "segment_trend",
                metrics,
                segment_id=segment,
                evidence="statistical_association",
            )
            sessions = {}
            for r in items:
                sessions.setdefault(r.get("session_id"), []).append(r)
            fatigue = []
            for session, values in sessions.items():
                if session is not None and len(values) >= 5:
                    delta = [float(r.get("cum_delta_at_seg_end_ms") or 0) for r in values]
                    fatigue.append({"session_id": session, "slope": float(theilslopes(delta)[0])})
            self._insight(
                conn, items, "session_fatigue_drift", {"sessions": fatigue}, segment_id=segment
            )

    @staticmethod
    def false_wall_impact(row, z) -> bool:
        # A flag for human review, never rewrites noisy valid_run/impact labels.
        trajectory = row.get("mean_abs_lateral_offset_m")
        return bool(
            row.get("inferred_wall_impact_count", 0) > 0
            and row["exit_speed_res"] >= -5
            and abs(z[7]) <= 2
            and trajectory is not None
            and trajectory <= 1.5
            and (row.get("path_length_m") or 0) > 0
        )

    @threadpool_limits.wrap(limits=1)
    def tier_1b(self, conn, rows, should_yield=lambda: False):
        x = np.array([[r[k] for k in FEATURE_NAMES] for r in rows])
        # Fit on the earlier prefix and score the subsequent observations.
        split = max(10, len(rows) * 2 // 3)
        train = x[:split]
        center = np.median(train, axis=0)
        scale = np.maximum(np.median(abs(train - center), axis=0) * 1.4826, 1e-3)
        z = (x - center) / scale
        if should_yield():
            return
        forest = IsolationForest(n_estimators=64, random_state=42, n_jobs=1).fit(z[:split])
        forest_scores = -forest.decision_function(z)
        # MCD on varying dimensions; regularized pseudoinverse for degenerate small samples.
        varying = np.std(z[:split], axis=0) > 1e-6
        distance = np.zeros(len(rows))
        if varying.any():
            zz = z[:, varying]
            if len(train) > 2 * zz.shape[1] and np.linalg.matrix_rank(zz[:split]) == zz.shape[1]:
                robust = MinCovDet(random_state=42).fit(zz[:split])
                distance = robust.mahalanobis(zz)
            else:
                cov = np.atleast_2d(np.cov(zz[:split], rowvar=False))
                inverse = np.linalg.pinv(cov + np.eye(zz.shape[1]) * 0.1)
                distance = np.einsum("ij,jk,ik->i", zz, inverse, zz)
        threshold = float(max(np.quantile(distance[:split], 0.975), 1.0))
        for i, row in enumerate(rows):
            if should_yield():
                return
            contributors = dict(zip(FEATURE_NAMES, z[i].tolist(), strict=True))
            for detector, score, cutoff in (
                ("isolation_forest", forest_scores[i], 0.0),
                ("robust_mahalanobis", distance[i], threshold),
            ):
                key = (row["run_id"], row["segment_id"], detector, VERSION)
                conn.execute(
                    "INSERT OR REPLACE INTO intel_anomalies "
                    "(anomaly_id,run_id,segment_id,comparability_key,player_id,detector,score,"
                    "threshold,is_anomaly,false_wall_impact_flag,contributors_json,model_version,"
                    "created_at,stale) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,0)",
                    (
                        hashlib.sha256(_json(key).encode()).hexdigest(),
                        row["run_id"],
                        row["segment_id"],
                        row["comparability_key"],
                        row["player_id"],
                        detector,
                        float(score),
                        cutoff,
                        int(score > cutoff),
                        int(self.false_wall_impact(row, z[i])),
                        _json(contributors),
                        VERSION,
                        _now(),
                    ),
                )

    @staticmethod
    def walk_forward_splits(rows):
        """Expanding prefixes, with no run or timestamp straddling a fold boundary."""
        timestamps = list(dict.fromkeys(r["created_at"] for r in rows))
        start = max(2, len(timestamps) // 2)
        for block in np.array_split(np.arange(start, len(timestamps)), 3):
            if not len(block):
                continue
            train_times = set(timestamps[: block[0]])
            test_times = {timestamps[i] for i in block}
            yield (
                np.array([i for i, r in enumerate(rows) if r["created_at"] in train_times]),
                np.array([i for i, r in enumerate(rows) if r["created_at"] in test_times]),
            )

    @threadpool_limits.wrap(limits=1)
    def tier_1c(
        self,
        conn,
        rows,
        manifest,
        should_yield=lambda: False,
        targets=("cum_delta_at_seg_end_ms", "exit_speed_res"),
    ):
        x = np.array([[r[k] for k in FEATURE_NAMES] for r in rows])
        timestamps = list(dict.fromkeys(r["created_at"] for r in rows))
        if len(timestamps) < 5:
            return []
        train_end = max(2, int(len(timestamps) * 0.6))
        cal_end = max(train_end + 1, int(len(timestamps) * 0.85))
        train_times = set(timestamps[:train_end])
        cal_times = set(timestamps[train_end:cal_end])
        tuning_rows = [r for r in rows if r["created_at"] in train_times]
        factories = {
            "ridge": lambda: make_pipeline(RobustScaler(), Ridge(alpha=1.0)),
            "elastic_net": lambda: make_pipeline(
                RobustScaler(), ElasticNet(alpha=0.01, l1_ratio=0.2, max_iter=5000)
            ),
            "hist_gradient_boosting": lambda: HistGradientBoostingRegressor(
                max_iter=60, max_leaf_nodes=7, min_samples_leaf=5, random_state=42
            ),
        }
        results = []
        for target in targets:
            # Do not let the exit-speed target appear in its own feature matrix.
            columns = [i for i, k in enumerate(FEATURE_NAMES) if k != target]
            xx = x[:, columns]
            y = np.array([float(r.get(target) or 0) for r in rows])
            scores = {name: [] for name in factories}
            naive, folds = [], []
            # Selection sees only the training prefix, never calibration/monitor labels.
            for train, test in self.walk_forward_splits(tuning_rows):
                if should_yield():
                    return results
                folds.append(
                    {
                        "train_run_ids": sorted({rows[i]["run_id"] for i in train}),
                        "test_run_ids": sorted({rows[i]["run_id"] for i in test}),
                    }
                )
                naive.append(float(np.mean(abs(y[test] - np.median(y[train])))))
                for name, factory in factories.items():
                    model = factory().fit(xx[train], y[train])
                    scores[name].append(float(np.mean(abs(y[test] - model.predict(xx[test])))))
            best = min(scores, key=lambda name: np.mean(scores[name]))
            # Distinct chronological train / calibration / coverage-monitor prefixes.
            train = np.array([i for i, r in enumerate(rows) if r["created_at"] in train_times])
            cal = np.array([i for i, r in enumerate(rows) if r["created_at"] in cal_times])
            test = np.array(
                [i for i, r in enumerate(rows) if r["created_at"] not in train_times | cal_times]
            )
            if should_yield():
                return results
            model = factories[best]().fit(xx[train], y[train])
            cal_errors = abs(y[cal] - model.predict(xx[cal]))
            # One score per run: maximum error covers correlated segments conservatively.
            run_errors = {}
            for index, error in zip(cal, cal_errors, strict=True):
                run_id = rows[index]["run_id"]
                run_errors[run_id] = max(float(error), run_errors.get(run_id, 0.0))
            radius = conformal_radius(list(run_errors.values()))
            errors = abs(y[test] - model.predict(xx[test]))
            coverage = float(np.mean(errors <= radius)) if np.isfinite(radius) else None
            importance = permutation_importance(
                model,
                xx[test],
                y[test],
                scoring="neg_mean_absolute_error",
                n_repeats=3,
                random_state=42,
                n_jobs=1,
            ).importances_mean
            metrics = {
                "target": target,
                "best_model": best,
                "walk_forward_mae": {k: float(np.mean(v)) for k, v in scores.items()},
                "naive_mae": float(np.mean(naive)),
                "folds": folds,
                "calibration_runs": len(run_errors),
                "calibration_status": "calibrated"
                if np.isfinite(radius)
                else "insufficient_calibration_samples",
                "radius": radius if np.isfinite(radius) else None,
                "nominal_coverage": 0.9,
                "coverage": coverage,
                "rolling_coverage": [
                    float(np.mean(errors[max(0, i - 9) : i + 1] <= radius))
                    for i in range(len(errors))
                ]
                if np.isfinite(radius)
                else [],
                "permutation_importance": dict(
                    zip([FEATURE_NAMES[i] for i in columns], importance.tolist(), strict=True)
                ),
            }
            drift = {
                FEATURE_NAMES[i]: population_stability_index(x[train, i], x[test, i])
                for i in range(x.shape[1])
            }
            bundle = {
                "model": model,
                "columns": columns,
                "radius": radius,
                "reference_features": x[train],
                "target": target,
                "metrics": metrics,
            }
            if should_yield():
                return results
            self.save_artifact(conn, bundle, manifest, rows, target, metrics, drift)
            self._insight(conn, rows, "prediction_diagnostic_" + target, metrics)
            results.append(metrics)
        return results

    def save_artifact(self, conn, bundle, manifest, rows, target, metrics, drift):
        if manifest.non_ml_count or not {r["run_id"] for r in rows} <= set(manifest.run_ids):
            raise ValueError("Non-ML data attempted to enter model artifact")
        # Recheck policy immediately before saving; do not persist a fit if consent changed.
        if self.extractor.manifest().manifest_sha256 != manifest.manifest_sha256:
            raise ValueError("Training eligibility changed during fit")
        self.artifact_dir.mkdir(parents=True, exist_ok=True)
        identity = uuid.uuid4().hex
        path = self.artifact_dir / f"{identity}.joblib"
        temporary = path.with_suffix(".tmp")
        joblib.dump(bundle, temporary)
        digest = hashlib.sha256(temporary.read_bytes()).hexdigest()
        temporary.replace(path)
        conn.execute(
            "INSERT INTO intel_models "
            "(model_id,model_kind,comparability_key,player_id,version,artifact_path,artifact_sha256,"
            "training_manifest_sha256,training_run_ids_json,non_ml_count,cv_metrics_json,"
            "drift_metrics_json,stale,invalidated_reason,trained_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,0,NULL,?)",
            (
                identity,
                target,
                rows[0]["comparability_key"],
                rows[0]["player_id"],
                VERSION,
                str(path),
                digest,
                manifest.manifest_sha256,
                _json(sorted({r["run_id"] for r in rows})),
                manifest.non_ml_count,
                _json(metrics),
                _json(drift),
                _now(),
            ),
        )

    def load_artifact(self, model_id: str):
        with sqlite3.connect(self.intelligence_db) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM intel_models WHERE model_id=?", (model_id,)
            ).fetchone()
        if row is None or row["stale"] or row["non_ml_count"]:
            raise ValueError("Model missing, stale or ineligible")
        current = set(self.extractor.manifest().run_ids)
        if not set(json.loads(row["training_run_ids_json"])) <= current:
            raise ValueError("Model training eligibility has been revoked")
        path = Path(row["artifact_path"]).resolve()
        if not path.is_relative_to(self.artifact_dir.resolve()):
            raise ValueError("Artifact outside model directory")
        # Read once, hash and deserialize the same bytes (no path replacement race).
        import io

        payload = path.read_bytes()
        if hashlib.sha256(payload).hexdigest() != row["artifact_sha256"]:
            raise ValueError("Artifact SHA-256 mismatch")
        with threadpool_limits(limits=1):
            return joblib.load(io.BytesIO(payload))

    @staticmethod
    def predict_interval(bundle, features):
        with threadpool_limits(limits=1):
            prediction = bundle["model"].predict(np.asarray(features)[:, bundle["columns"]])
        return np.column_stack((prediction - bundle["radius"], prediction + bundle["radius"]))

    def tier_1d(self, conn, rows, should_yield=lambda: False):
        """Spatial precursor associations, plus robust mean/variance change diagnostics."""
        trajectories = self.extractor.trajectory_snapshot({r["run_id"] for r in rows}, should_yield)
        groups = {}
        for row in rows:
            groups.setdefault(row["segment_id"], []).append(row)
        for segment, items in groups.items():
            if should_yield():
                return
            deficits = np.array([float(r.get("deficit_ms_median") or 0) for r in items])
            poor_ids = {
                r["run_id"] for r, d in zip(items, deficits, strict=True) if d > np.median(deficits)
            }
            start = float(items[0].get("s_start_m") or 0)
            candidates = [
                r
                for r in rows
                if start - 80 <= float(r.get("s_start_m") or 0) <= start + 20
                and r["segment_id"] != segment
            ]
            effects = {}
            for feature in FEATURE_NAMES:
                poor = [r[feature] for r in candidates if r["run_id"] in poor_ids]
                normal = [r[feature] for r in candidates if r["run_id"] not in poor_ids]
                if len(poor) >= 3 and len(normal) >= 3:
                    effects[feature] = float(np.median(poor) - np.median(normal))
            trajectory_effects = {}
            for feature in ("speed_mean", "speed_loss", "curvature"):
                motif = {
                    run: [w[feature] for w in windows if start - 80 <= w["s_start_m"] <= start + 20]
                    for run, windows in trajectories.items()
                }
                poor = [np.mean(v) for run, v in motif.items() if v and run in poor_ids]
                normal = [np.mean(v) for run, v in motif.items() if v and run not in poor_ids]
                if len(poor) >= 3 and len(normal) >= 3:
                    trajectory_effects[feature] = float(np.median(poor) - np.median(normal))
            changes = []
            for i in range(5, len(deficits) - 4):
                before, after = deficits[:i], deficits[i:]
                scale = max(_summary(before)["mad"] * 1.4826, 1.0)
                mean_shift = abs(float(np.mean(after) - np.mean(before))) / scale
                variance_ratio = float((np.var(after) + 1) / (np.var(before) + 1))
                if mean_shift > 3 or variance_ratio > 4 or variance_ratio < 0.25:
                    changes.append(
                        {
                            "run_id": items[i]["run_id"],
                            "mean_shift": mean_shift,
                            "variance_ratio": variance_ratio,
                        }
                    )
            self._insight(
                conn,
                items,
                "upstream_precursor",
                {
                    "window_m": [start - 80, start + 20],
                    "feature_effects": effects,
                    "trajectory_effects": trajectory_effects,
                    "trajectory_runs": len(trajectories),
                    "changepoints": changes,
                    "multiple_testing_adjusted": False,
                },
                segment_id=segment,
                evidence="statistical_association",
            )

    def run(self, *, heavy: bool = True, should_yield=lambda: False):
        manifest, rows = self.extractor.extract()
        groups = {}
        for row in rows:
            groups.setdefault((row["comparability_key"], row["player_id"]), []).append(row)
        report = {"runs": len(manifest.run_ids), "scopes": len(groups), "heavy_deferred": False}
        # Buffer outputs privately: fitting must hold neither lifecycle nor DB writer locks.
        with threadpool_limits(limits=1), closing(sqlite3.connect(":memory:")) as conn:
            ensure_model_tables(conn)
            for items in groups.values():
                n = len({r["run_id"] for r in items})
                if n >= 5:
                    self.tier_1a(conn, items)
                if not heavy or should_yield():
                    report["heavy_deferred"] = True
                    continue
                if n >= 15 or len(items) >= 30:
                    self.tier_1b(conn, items, should_yield)
                if should_yield():
                    report["heavy_deferred"] = True
                    continue
                if n >= 25:
                    self.tier_1c(conn, items, manifest, should_yield)
                if should_yield():
                    report["heavy_deferred"] = True
                    continue
                if n >= 20:
                    self.tier_1d(conn, items, should_yield)
            # Cross-map cold-start transfer uses residual targets within the same game,
            # ruleset, player, segment kind and surface; raw map times are never pooled.
            pooled = {}
            for row in rows:
                key = (
                    row.get("game"),
                    row.get("ruleset"),
                    row["player_id"],
                    row["segment_kind"],
                    row["dominant_surface"],
                )
                pooled.setdefault(key, []).append(row)
            for key, items in pooled.items():
                if len({r["comparability_key"] for r in items}) < 2 or len(items) < 100:
                    continue
                if not heavy or should_yield():
                    report["heavy_deferred"] = True
                    continue
                pooled_key = "pooled:" + hashlib.sha256(_json(key).encode()).hexdigest()[:20]
                pooled_rows = [{**r, "comparability_key": pooled_key} for r in items]
                self.tier_1c(conn, pooled_rows, manifest, should_yield, targets=("exit_speed_res",))
            with lifecycle_operation_lock(self.extractor.base_dir):
                self.extractor._reconcile()
                if self.extractor._manifest_locked().manifest_sha256 != manifest.manifest_sha256:
                    raise ValueError("Training eligibility changed before publication")
                with closing(sqlite3.connect(self.intelligence_db)) as target, target:
                    for table in (
                        "intel_baselines",
                        "intel_insights",
                        "intel_anomalies",
                        "intel_models",
                    ):
                        cursor = conn.execute(f"SELECT * FROM {table}")
                        columns = [item[0] for item in cursor.description]
                        values = cursor.fetchall()
                        if table == "intel_models":
                            for model in values:
                                record = dict(zip(columns, model, strict=True))
                                target.execute(
                                    "UPDATE intel_models SET stale=1, "
                                    "invalidated_reason='superseded' WHERE comparability_key=? "
                                    "AND player_id=? AND model_kind=? AND stale=0",
                                    (
                                        record["comparability_key"],
                                        record["player_id"],
                                        record["model_kind"],
                                    ),
                                )
                        placeholders = ",".join("?" for _ in columns)
                        target.executemany(
                            f"INSERT OR REPLACE INTO {table} ({','.join(columns)}) "
                            f"VALUES ({placeholders})",
                            values,
                        )
        return report
