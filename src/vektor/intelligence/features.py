"""Causal, map-invariant features and fail-closed training provenance."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from vektor.practice.tombstones import lifecycle_operation_lock

FEATURE_NAMES = (
    "entry_speed_res",
    "min_speed_res",
    "exit_speed_res",
    "brake_overlap_ms",
    "brake_onset_rel_m",
    "apex_lat_offset",
    "throttle_ratio",
    "steer_reversal_rate",
    "mean_slip",
)
_RAW = (
    "entry_speed_kmh",
    "min_speed_kmh",
    "exit_speed_kmh",
    "brake_overlap_ms",
    "brake_onset_rel_m",
    "apex_abs_lateral_offset_m",
    "throttle_ratio",
    "steer_reversal_rate",
    "mean_slip",
)


@dataclass(frozen=True)
class TrainingEligibilityManifest:
    run_ids: tuple[str, ...]
    excluded_public_ids: tuple[str, ...]
    manifest_sha256: str
    non_ml_count: int = 0

    def __post_init__(self) -> None:
        if self.non_ml_count != 0:
            raise ValueError("Non-ML data in training manifest")


class FeatureExtractor:
    """Reads both stores; missing source records cannot authorize ML training."""

    def __init__(self, intelligence_db: Path, run_db: Path) -> None:
        self.intelligence_db = Path(intelligence_db)
        self.run_db = Path(run_db)
        self.base_dir = self.run_db.parent

    def _reconcile(self):
        from vektor.intelligence.indexer import IntelligenceIndexer

        IntelligenceIndexer(self.base_dir).reconcile_against_tombstones()

    def manifest(self) -> TrainingEligibilityManifest:
        with lifecycle_operation_lock(self.base_dir):
            self._reconcile()
            return self._manifest_locked()

    def _manifest_locked(self) -> TrainingEligibilityManifest:
        accepted, excluded, policies = [], [], []
        uri = self.run_db.resolve().as_uri() + "?mode=ro"
        with (
            closing(sqlite3.connect(self.intelligence_db)) as intel,
            closing(sqlite3.connect(uri, uri=True, timeout=15)) as src,
        ):
            src.row_factory = sqlite3.Row
            src.execute("PRAGMA busy_timeout=15000")
            # Do not trust a potentially stale/materialized eligibility view alone.
            candidates = intel.execute(
                "SELECT r.run_id FROM intel_runs r JOIN v_trainable_runs v "
                "ON v.run_id=r.run_id WHERE r.ml_training_allowed=1 AND r.deleted_flag=0 "
                "AND r.curation_status='active' AND r.is_reference=0 ORDER BY r.run_id"
            ).fetchall()
            public = src.execute("SELECT * FROM public_sources").fetchall()
            excluded.extend(
                r[0]
                for r in intel.execute(
                    "SELECT run_id FROM intel_runs WHERE ml_training_allowed=0 ORDER BY run_id"
                )
            )
            for (run_id,) in candidates:
                row = src.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
                if row is None:
                    excluded.append(run_id)
                    continue
                try:
                    context = json.loads(row["context_json"])
                    policy = context.get("public_policy")
                    matching = [
                        p
                        for p in public
                        if p["source_id"] == run_id
                        or (policy and p["origin_url"] == policy.get("origin_url"))
                    ]
                    allowed = not context.get("is_reference", False)
                    if "is_reference" in dict(row):
                        allowed &= row["is_reference"] == 0
                    allowed &= context.get("ml_training_allowed", True) is True
                    public_hint = (
                        context.get("source_license") is not None
                        or context.get("mod_state") == "tmdojo"
                    )
                    if "obs_meta_json" in dict(row):
                        metadata = json.loads(row["obs_meta_json"] or "{}")
                        public_hint |= any(
                            p.get("source") in ("public_api", "replay_file")
                            for p in metadata.get("provenances", [])
                        )
                    if public_hint and policy is None:
                        allowed = False
                    if policy is not None:
                        allowed &= policy.get("ml_training_allowed") is True
                        # Public data must have a registered policy as well as context consent.
                        allowed &= bool(matching)
                    allowed &= all(p["ml_training_allowed"] == 1 for p in matching)
                except (TypeError, ValueError, AttributeError):
                    allowed = False
                if not allowed:
                    excluded.append(run_id)
                    continue
                accepted.append(run_id)
                digest = intel.execute(
                    "SELECT source_digest FROM intel_runs WHERE run_id=?", (run_id,)
                ).fetchone()[0]
                policies.append((run_id, digest, context, [dict(p) for p in matching]))
        if (self.run_db.parent / "practice.db").is_file():
            from vektor.practice.tombstones import (
                list_excluded_run_ids,
                list_pending_delete_run_ids,
            )

            blocked = list_excluded_run_ids(self.run_db.parent) | list_pending_delete_run_ids(
                self.run_db.parent
            )
            practice_uri = (self.base_dir / "practice.db").resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(practice_uri, uri=True, timeout=15)) as practice:
                blocked.update(
                    r[0]
                    for r in practice.execute(
                        "SELECT run_id FROM deleted_tombstones WHERE status='active'"
                    )
                )
            excluded.extend(sorted(set(accepted) & blocked))
            accepted = [r for r in accepted if r not in blocked]
            policies = [p for p in policies if p[0] not in blocked]
        excluded = sorted(set(excluded))
        payload = json.dumps(
            {"eligible": policies, "excluded": excluded}, sort_keys=True, separators=(",", ":")
        ).encode()
        return TrainingEligibilityManifest(
            tuple(accepted),
            tuple(excluded),
            hashlib.sha256(payload).hexdigest(),
            non_ml_count=len(set(accepted) & set(excluded)),
        )

    def extract(self, comparability_key: str | None = None, player_id: str | None = None):
        """Return manifest and chronological segment dicts; residuals use prior runs only."""
        with lifecycle_operation_lock(self.base_dir):
            self._reconcile()
            return self._extract_locked(comparability_key, player_id)

    def _extract_locked(self, comparability_key, player_id):
        manifest = self._manifest_locked()
        with closing(sqlite3.connect(self.intelligence_db)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT s.*, r.* FROM intel_segments s "
                "JOIN intel_runs r ON r.run_id=s.run_id "
                "ORDER BY julianday(r.created_at), r.run_id, s.id"
            ).fetchall()
        eligible = set(manifest.run_ids)
        history: dict[tuple, list[np.ndarray]] = {}
        output = []
        # All segments within a run use the same prior-run history.
        pending: list[tuple[tuple, np.ndarray]] = []
        previous = None
        for row in rows:
            item = dict(row)
            created = datetime.fromisoformat(item["created_at"].replace("Z", "+00:00"))
            item["created_at"] = (
                created.replace(tzinfo=created.tzinfo or UTC).astimezone(UTC).isoformat()
            )
            if item["run_id"] not in eligible:
                continue
            if comparability_key is not None and item["comparability_key"] != comparability_key:
                continue
            if player_id is not None and item["player_id"] != player_id:
                continue
            if previous != item["run_id"]:
                for key, values in pending:
                    history.setdefault(key, []).append(values)
                pending = []
                previous = item["run_id"]
            key = (
                item["comparability_key"],
                item["player_id"],
                item["segment_kind"],
                item["dominant_surface"],
            )
            values = np.array([float(item.get(k) or 0) for k in _RAW])
            values = np.nan_to_num(values)
            center = np.median(history[key], axis=0) if history.get(key) else values.copy()
            features = values.copy()
            features[:3] -= center[:3]
            item.update(zip(FEATURE_NAMES, features, strict=True))
            item["feature_group"] = key[-2:]
            output.append(item)
            pending.append((key, values))
        return manifest, output

    def trajectory_for_run(self, run_id: str, *, s_grid=None, window_m=20):
        """Read telemetry in the same guarded eligibility snapshot as the source policy."""
        with lifecycle_operation_lock(self.base_dir):
            self._reconcile()
            if run_id not in self._manifest_locked().run_ids:
                raise ValueError("Run is not eligible for trajectory ML")
            uri = self.run_db.resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as src:
                columns = {r[1] for r in src.execute("PRAGMA table_info(runs)")}
                if "obs_npz_path" not in columns:
                    return []
                row = src.execute(
                    "SELECT obs_npz_path FROM runs WHERE run_id=?", (run_id,)
                ).fetchone()
            if not row or not row[0]:
                return []
            path = Path(row[0])
            if not path.is_absolute():
                path = self.base_dir / path
            if not path.resolve().is_relative_to(self.base_dir.resolve()):
                raise ValueError("Telemetry outside store")
            return self.trajectory_windows(path, s_grid=s_grid, window_m=window_m)

    def trajectory_snapshot(self, run_ids, should_yield=lambda: False):
        """Compact 1 m sliding-window motifs; snapshot all requested telemetry once."""
        result = {}
        with lifecycle_operation_lock(self.base_dir):
            self._reconcile()
            eligible = set(self._manifest_locked().run_ids)
            uri = self.run_db.resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as src:
                columns = {r[1] for r in src.execute("PRAGMA table_info(runs)")}
                if "obs_npz_path" not in columns:
                    return result
                paths = dict(src.execute("SELECT run_id,obs_npz_path FROM runs"))
            for run_id in sorted(set(run_ids) & eligible):
                if should_yield():
                    break
                if not paths.get(run_id):
                    continue
                path = Path(paths[run_id])
                if not path.is_absolute():
                    path = self.base_dir / path
                if not path.resolve().is_relative_to(self.base_dir.resolve()):
                    raise ValueError("Telemetry outside store")
                summaries = []
                for window in self.trajectory_windows(path):
                    values = window["values"]
                    heading = np.diff(values[:, :3], axis=0)
                    curvature = np.linalg.norm(np.diff(heading, axis=0), axis=1)
                    summaries.append(
                        {
                            "s_start_m": window["s_start_m"],
                            "speed_mean": float(np.mean(values[:, 3])),
                            "speed_loss": float(values[0, 3] - values[-1, 3]),
                            "curvature": float(np.mean(curvature)),
                        }
                    )
                result[run_id] = summaries
        return result

    @staticmethod
    def trajectory_windows(npz_path: Path, *, s_grid=None, window_m: int = 20):
        """Interpolate telemetry onto aligned 1 m grid; never load object/pickle arrays."""
        if window_m < 2:
            raise ValueError("Spatial window must be at least 2 m")
        with np.load(npz_path, allow_pickle=False) as data:
            pos = np.asarray(data["pos"], dtype=float)
            if len(pos) < 2:
                return []
            if s_grid is None and "s_m" in data:
                s_grid = data["s_m"]
            s = (
                np.asarray(s_grid, dtype=float)
                if s_grid is not None
                else np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(pos, axis=0), axis=1))]
            )
            speed = np.asarray(data["speed_ms"], dtype=float) * 3.6
        if len(s) != len(pos) or not np.all(np.isfinite(s)) or np.any(np.diff(s) < 0):
            raise ValueError("Alignment grid must be finite, monotonic and match observations")
        s, indices = np.unique(s, return_index=True)
        grid = np.arange(np.ceil(s[0]), np.floor(s[-1]) + 1)
        aligned = np.column_stack(
            [np.interp(grid, s, pos[indices, axis]) for axis in range(3)]
            + [np.interp(grid, s, speed[indices])]
        )
        return [
            {
                "s_start_m": float(grid[i]),
                "s_end_m": float(grid[i + window_m]),
                "values": aligned[i : i + window_m + 1].copy(),
            }
            for i in range(max(0, len(grid) - window_m))
        ]
