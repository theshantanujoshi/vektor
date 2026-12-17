"""SQLite + NPZ local storage backend preserving strict on-device privacy."""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
import os
import re
import sqlite3
import sys
import uuid
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import numpy as np

from vektor.core.schema import (
    CanonicalRun,
    CoachingHypothesis,
    HypothesisStatus,
    InferredDecision,
    NormalizedEvent,
    PerformanceAttribution,
    Provenance,
    PublicSourcePolicy,
    RawObservation,
    RunContext,
    RunOutcome,
    Vec3,
)
from vektor.practice.tombstones import (
    assert_runs_not_deleting,
    is_delete_execution_lock_held,
    is_run_pending_delete_outbox,
    lifecycle_operation_lock,
    list_pending_delete_run_ids,
)

if TYPE_CHECKING:
    from vektor.alignment.segments import TrackSegment
    from vektor.alignment.track_geometry import TrackGeometry

_TERMINAL_HYPOTHESIS_STATUSES: frozenset[HypothesisStatus] = frozenset(
    {
        HypothesisStatus.SUPPORTED,
        HypothesisStatus.REFUTED,
        HypothesisStatus.INCONCLUSIVE,
        HypothesisStatus.NOT_EXECUTED,
    }
)
_EVAL_INT_SUMMARY_KEYS: tuple[str, ...] = (
    "baseline_runs",
    "followup_valid_runs",
    "followup_invalid_runs",
    "adhered_runs",
    "non_adhered_runs",
)
_EVAL_FLOAT_SUMMARY_KEYS: tuple[str, ...] = (
    "baseline_median_ms",
    "observed_effect_ms",
    "required_threshold_ms",
)
_VALID_NOISE_SOURCES: frozenset[str] = frozenset(
    {"empirical_baseline_t95", "small_sample_fallback"}
)


class ReferenceCitationError(ValueError):
    """Raised when unforced deletion targets a reference run cited by remaining analyses."""


class RunIdentityConflictError(ValueError):
    """A persisted run ID cannot be reused for different source inputs."""


class HypothesisTransitionConflictError(ValueError):
    """Raised when a hypothesis status transition violates allowed source states."""


@dataclass(frozen=True)
class DeleteRunReport:
    """Deterministic audit report describing all mutations inside LocalRunStore.delete_run."""

    deleted: bool
    run_id: str
    obs_npz_path: str | None
    cascaded_hypothesis_ids: tuple[str, ...] = ()
    pruned_hypothesis_ids: tuple[str, ...] = ()
    invalidated_hypothesis_ids: tuple[str, ...] = ()
    updated_snapshot_ids: tuple[str, ...] = ()
    deleted_snapshot_ids: tuple[str, ...] = ()
    updated_attribution_ids: tuple[str, ...] = ()
    cascaded_attribution_ids: tuple[str, ...] = ()


@dataclass
class _VerifiedVerdictGrant:
    db_path: Path
    hypothesis: CoachingHypothesis
    hypothesis_id: str
    status: HypothesisStatus
    consumed: bool = False


_VERDICT_GRANT_STACK: contextvars.ContextVar[tuple[_VerifiedVerdictGrant, ...]] = (
    contextvars.ContextVar("_vektor_verified_verdict_grant_stack", default=())
)
_ISSUER_CLAIMED: bool = False


def _has_valid_evaluation_summary(summary: dict[str, float | int | str]) -> bool:
    for key in _EVAL_INT_SUMMARY_KEYS:
        val = summary.get(key)
        if isinstance(val, bool) or not isinstance(val, int):
            return False
    if int(summary["baseline_runs"]) < 1:
        return False
    for key in _EVAL_FLOAT_SUMMARY_KEYS:
        val = summary.get(key)
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return False
    return summary.get("noise_source") in _VALID_NOISE_SOURCES


def _claim_verified_verdict_issuer() -> Callable[
    [LocalRunStore, CoachingHypothesis], contextlib.AbstractContextManager[None]
]:
    """Register and return the one-shot terminal verdict save issuer for vektor.pipeline."""
    global _ISSUER_CLAIMED
    if hasattr(sys, "_getframe"):
        caller_module = sys._getframe(1).f_globals.get("__name__")
        if caller_module != "vektor.pipeline":
            raise RuntimeError(f"Unauthorized terminal verdict issuer claim from '{caller_module}'")
    if _ISSUER_CLAIMED:
        raise RuntimeError("Terminal verdict issuer has already been claimed")
    _ISSUER_CLAIMED = True

    @contextmanager
    def _grant_scope(store: LocalRunStore, hypothesis: CoachingHypothesis) -> Iterator[None]:
        grant = _VerifiedVerdictGrant(
            db_path=store.db_path.resolve(),
            hypothesis=hypothesis,
            hypothesis_id=hypothesis.hypothesis_id,
            status=hypothesis.status,
        )
        token = _VERDICT_GRANT_STACK.set((*_VERDICT_GRANT_STACK.get(), grant))
        try:
            yield
        finally:
            grant.consumed = True
            _VERDICT_GRANT_STACK.reset(token)

    return _grant_scope


def _classify_snapshot_ownership(
    snap_id: str,
    snap_comp_key: str,
    payload: dict[str, Any],
    run_id: str,
) -> Literal["owned", "other", "unknown"]:
    if "owner_run_id" in payload:
        owner = payload["owner_run_id"]
        if owner is None:
            return "unknown"
        return "owned" if str(owner) == run_id else "other"
    return "owned" if snap_id == f"snap_{run_id}_{snap_comp_key}" else "other"


def _append_provenance_note(prov: Provenance, tag: str) -> Provenance:
    note = f"{prov.note}; {tag}" if prov.note else tag
    return prov.model_copy(update={"note": note})


def default_data_dir() -> Path:
    """Resolve local data directory from VEKTOR_HOME or ~/.vektor."""
    override = os.environ.get("VEKTOR_HOME")
    return Path(override).expanduser() if override else Path.home() / ".vektor"


def _safe_npz_stem(run_id: str) -> str:
    """Sanitize arbitrary run IDs into safe unique filenames inside obs_dir."""
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", run_id).strip(".") or "run"
    digest = hashlib.sha256(run_id.encode("utf-8")).hexdigest()[:10]
    return f"{cleaned[:64]}_{digest}"


def is_owned_observation_path(obs_dir: Path, run_id: str, path: Path) -> bool:
    """Recognize contained legacy and immutable versioned archives for one run."""
    from vektor.practice.cleanup import check_cleanup_path
    from vektor.practice.deletion_models import UnsafeSourcePathError

    stem = re.escape(_safe_npz_stem(run_id))
    if not re.fullmatch(rf"{stem}(?:--[0-9a-f]{{32}})?\.npz", path.name):
        return False
    if path.parent != obs_dir.absolute():
        return False
    try:
        check_cleanup_path(str(path), (obs_dir,), (".npz",))
    except (OSError, UnsafeSourcePathError):
        return False
    return True


class LocalRunStore:
    """Self-contained SQLite + NPZ repository for player history, references, and hypotheses."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = (Path(base_dir) if base_dir is not None else default_data_dir()).resolve()
        self.obs_dir = self.base_dir / "observations"
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.obs_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.base_dir / "vektor.db"
        self._orphan_scan: Any = None
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            with conn:
                yield conn

    @contextmanager
    def _write_tx(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=15.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout = 15000")
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            with contextlib.suppress(sqlite3.Error):
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    player_id TEXT NOT NULL,
                    comparability_key TEXT NOT NULL,
                    is_reference INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    total_time_ms REAL NOT NULL,
                    valid_run INTEGER NOT NULL,
                    context_json TEXT NOT NULL,
                    events_json TEXT NOT NULL,
                    decisions_json TEXT NOT NULL,
                    outcome_json TEXT NOT NULL,
                    obs_meta_json TEXT NOT NULL,
                    obs_npz_path TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_runs_comp ON runs(comparability_key, is_reference);

                CREATE TABLE IF NOT EXISTS attributions (
                    attribution_id TEXT PRIMARY KEY,
                    target_run_id TEXT NOT NULL,
                    comparability_key TEXT NOT NULL,
                    segment_id TEXT NOT NULL,
                    rank INTEGER NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_attr_run ON attributions(target_run_id);

                CREATE TABLE IF NOT EXISTS hypotheses (
                    hypothesis_id TEXT PRIMARY KEY,
                    comparability_key TEXT NOT NULL,
                    segment_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_hyp_comp ON hypotheses(comparability_key);

                CREATE TABLE IF NOT EXISTS track_snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    comparability_key TEXT NOT NULL,
                    reference_run_ids_json TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_snap_comp ON track_snapshots(comparability_key);

                CREATE TABLE IF NOT EXISTS public_sources (
                    source_id TEXT PRIMARY KEY,
                    origin_url TEXT NOT NULL,
                    license_name TEXT NOT NULL,
                    ml_training_allowed INTEGER NOT NULL,
                    artifact_path TEXT NOT NULL,
                    policy_json TEXT NOT NULL
                );
                """
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS storage_meta "
                "(key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            if conn.execute("SELECT 1 FROM runs LIMIT 1").fetchone() is None:
                from vektor.storage.comparability import library_scope_keys

                try:
                    no_history = not library_scope_keys(self.base_dir)
                except sqlite3.Error:
                    no_history = False
                if no_history:
                    conn.execute(
                        "INSERT OR IGNORE INTO storage_meta VALUES ('comparability_version', '2')"
                    )

    def _save_observations_npz(self, run: CanonicalRun) -> tuple[Path, dict[str, Any]]:
        from vektor.practice.cleanup import check_cleanup_path

        obs = run.observations
        n = len(obs)
        seq = np.array([o.seq for o in obs], dtype=np.int32)
        t_ms = np.array([o.t_ms for o in obs], dtype=np.int64)
        pos = np.array([[o.pos.x, o.pos.y, o.pos.z] for o in obs], dtype=np.float64)
        vel = np.array([[o.vel.x, o.vel.y, o.vel.z] for o in obs], dtype=np.float64)
        speed_ms = np.array([o.speed_ms for o in obs], dtype=np.float64)

        has_heading = np.array([o.heading is not None for o in obs], dtype=bool)
        heading = np.array(
            [
                [o.heading.x, o.heading.y, o.heading.z] if o.heading else [0.0, 0.0, 0.0]
                for o in obs
            ],
            dtype=np.float64,
        )
        has_up = np.array([o.up is not None for o in obs], dtype=bool)
        up = np.array(
            [[o.up.x, o.up.y, o.up.z] if o.up else [0.0, 0.0, 0.0] for o in obs],
            dtype=np.float64,
        )

        # Deduplicate Provenance payloads while retaining exact per-frame attribution.
        prov_table: list[dict[str, Any]] = []
        prov_map: dict[str, int] = {}
        prov_idx = np.empty(n, dtype=np.int32)
        for i, o in enumerate(obs):
            key = o.provenance.model_dump_json()
            if key not in prov_map:
                prov_map[key] = len(prov_table)
                prov_table.append(o.provenance.model_dump(mode="json"))
            prov_idx[i] = prov_map[key]

        inputs_bytes = np.frombuffer(
            json.dumps([o.inputs for o in obs], separators=(",", ":")).encode("utf-8"),
            dtype=np.uint8,
        )
        extras_bytes = np.frombuffer(
            json.dumps([o.extras for o in obs], separators=(",", ":")).encode("utf-8"),
            dtype=np.uint8,
        )

        npz_path = self.obs_dir / f"{_safe_npz_stem(run.run_id)}--{uuid.uuid4().hex}.npz"
        temporary_path = npz_path.with_suffix(".tmp")
        # A failed/partial write never touches a previously committed archive.
        check_cleanup_path(str(npz_path), (self.obs_dir,), (".npz",))
        try:
            with temporary_path.open("xb") as archive:
                np.savez_compressed(
                    archive,
                    seq=seq,
                    t_ms=t_ms,
                    pos=pos,
                    vel=vel,
                    speed_ms=speed_ms,
                    has_heading=has_heading,
                    heading=heading,
                    has_up=has_up,
                    up=up,
                    prov_idx=prov_idx,
                    inputs_json=inputs_bytes,
                    extras_json=extras_bytes,
                )
                archive.flush()
                os.fsync(archive.fileno())
            os.replace(temporary_path, npz_path)
        except BaseException:
            temporary_path.unlink(missing_ok=True)
            raise
        meta = {
            "count": n,
            "provenances": prov_table,
            "obs_ids": [o.obs_id for o in obs],
        }
        return npz_path, meta

    def _load_observations_npz(
        self, run_id: str, npz_path: Path, meta: dict[str, Any]
    ) -> list[RawObservation]:
        if not is_owned_observation_path(self.obs_dir, run_id, npz_path):
            raise ValueError(f"Unowned observation archive for run '{run_id}'")
        with np.load(npz_path, allow_pickle=False) as data:
            seq = data["seq"]
            t_ms = data["t_ms"]
            pos = data["pos"]
            vel = data["vel"]
            speed_ms = data["speed_ms"]
            has_heading = data["has_heading"]
            heading = data["heading"]
            has_up = data["has_up"]
            up = data["up"]
            prov_idx = data["prov_idx"]
            inputs_list = json.loads(data["inputs_json"].tobytes().decode("utf-8"))
            extras_list = json.loads(data["extras_json"].tobytes().decode("utf-8"))

        provs = [Provenance.model_validate(p) for p in meta["provenances"]]
        obs_ids = meta["obs_ids"]

        observations: list[RawObservation] = []
        for i in range(int(meta["count"])):
            h_vec = (
                Vec3(x=float(heading[i, 0]), y=float(heading[i, 1]), z=float(heading[i, 2]))
                if bool(has_heading[i])
                else None
            )
            u_vec = (
                Vec3(x=float(up[i, 0]), y=float(up[i, 1]), z=float(up[i, 2]))
                if bool(has_up[i])
                else None
            )
            observations.append(
                RawObservation(
                    obs_id=obs_ids[i],
                    run_id=run_id,
                    seq=int(seq[i]),
                    t_ms=int(t_ms[i]),
                    pos=Vec3(x=float(pos[i, 0]), y=float(pos[i, 1]), z=float(pos[i, 2])),
                    vel=Vec3(x=float(vel[i, 0]), y=float(vel[i, 1]), z=float(vel[i, 2])),
                    speed_ms=float(speed_ms[i]),
                    heading=h_vec,
                    up=u_vec,
                    inputs=inputs_list[i],
                    extras=extras_list[i],
                    provenance=provs[int(prov_idx[i])],
                )
            )
        return observations

    def save_run(self, run: CanonicalRun, *, analysis_update: bool = False) -> None:
        """Insert immutable source inputs; explicitly update only derived analysis fields.

        Reingestion of identical inputs preserves existing derived analysis. The pipeline
        may update decisions and segment outcomes, never telemetry or source context.
        """
        with lifecycle_operation_lock(self.base_dir):
            from vektor.storage.comparability import assert_comparability_ready

            assert_comparability_ready(self.base_dir)
            assert_runs_not_deleting(self.base_dir, [run.run_id])
            with self._connect() as conn:
                existing = conn.execute(
                    "SELECT * FROM runs WHERE run_id = ?", (run.run_id,)
                ).fetchone()
            if existing is not None:
                stored = self._row_to_run(existing)
                exclude = {
                    "created_at": True,
                    "decisions": True,
                    "outcome": {"segment_outcomes"},
                }
                if stored.model_dump(exclude=exclude) != run.model_dump(exclude=exclude):
                    raise RunIdentityConflictError(
                        f"Run '{run.run_id}' already exists with different inputs"
                    )
                if analysis_update:
                    with self._write_tx() as conn:
                        conn.execute(
                            "UPDATE runs SET decisions_json = ?, outcome_json = ? WHERE run_id = ?",
                            (
                                json.dumps([d.model_dump(mode="json") for d in run.decisions]),
                                run.outcome.model_dump_json(),
                                run.run_id,
                            ),
                        )
                return
            npz_path, obs_meta = self._save_observations_npz(run)
            try:
                with self._write_tx() as conn:
                    conn.execute(
                        """
                    INSERT INTO runs (
                        run_id, player_id, comparability_key, is_reference, created_at,
                        total_time_ms, valid_run, context_json, events_json,
                        decisions_json, outcome_json, obs_meta_json, obs_npz_path
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                        (
                            run.run_id,
                            run.player_id,
                            run.context.comparability_key(),
                            1 if run.context.is_reference else 0,
                            run.created_at.isoformat(),
                            run.outcome.total_time_ms,
                            1 if run.outcome.valid_run else 0,
                            run.context.model_dump_json(),
                            json.dumps([e.model_dump(mode="json") for e in run.events]),
                            json.dumps([d.model_dump(mode="json") for d in run.decisions]),
                            run.outcome.model_dump_json(),
                            json.dumps(obs_meta),
                            str(npz_path),
                        ),
                    )
            except BaseException:
                # If a transaction wrapper raises after COMMIT, retain its referenced file.
                with self._connect() as conn:
                    referenced = conn.execute(
                        "SELECT 1 FROM runs WHERE obs_npz_path = ?", (str(npz_path),)
                    ).fetchone()
                if referenced is None:
                    npz_path.unlink(missing_ok=True)
                raise

    def _row_to_run(self, row: sqlite3.Row) -> CanonicalRun:
        run_id = str(row["run_id"])
        obs_meta = json.loads(row["obs_meta_json"])
        observations = self._load_observations_npz(run_id, Path(row["obs_npz_path"]), obs_meta)
        return CanonicalRun(
            run_id=run_id,
            player_id=str(row["player_id"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            context=RunContext.model_validate_json(row["context_json"]),
            observations=observations,
            events=[NormalizedEvent.model_validate(x) for x in json.loads(row["events_json"])],
            decisions=[
                InferredDecision.model_validate(x) for x in json.loads(row["decisions_json"])
            ],
            outcome=RunOutcome.model_validate_json(row["outcome_json"]),
        )

    def load_run(self, run_id: str) -> CanonicalRun:
        # Keep the archive alive from metadata selection through frame materialization.
        with lifecycle_operation_lock(self.base_dir):
            with self._connect() as conn:
                row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if row is None:
                raise KeyError(f"Run '{run_id}' not found in LocalRunStore")
            return self._row_to_run(row)

    def list_runs(
        self,
        *,
        comparability_key: str | None = None,
        is_reference: bool | None = None,
        player_id: str | None = None,
    ) -> list[CanonicalRun]:
        clauses: list[str] = []
        params: list[Any] = []
        if comparability_key is not None:
            clauses.append("comparability_key = ?")
            params.append(comparability_key)
        if is_reference is not None:
            clauses.append("is_reference = ?")
            params.append(1 if is_reference else 0)
        if player_id is not None:
            clauses.append("player_id = ?")
            params.append(player_id)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM runs {where} ORDER BY total_time_ms ASC"
        with lifecycle_operation_lock(self.base_dir):
            if comparability_key is not None:
                from vektor.storage.comparability import assert_comparability_ready

                assert_comparability_ready(self.base_dir)
            with self._connect() as conn:
                rows = conn.execute(sql, params).fetchall()
            return [self._row_to_run(r) for r in rows]

    def cleanup_observation_orphans(self, *, limit: int = 100) -> int:
        """Bound work to at most limit directory entries, preserving readers and references.

        Pending deletion owns archives until its durable cleanup stage completes.
        Legacy archive names are retained; only our versioned NPZ/temp names qualify.
        """
        from vektor.practice.cleanup import check_cleanup_path
        from vektor.practice.deletion_models import UnsafeSourcePathError

        removed = 0
        with lifecycle_operation_lock(self.base_dir):
            if limit <= 0 or list_pending_delete_run_ids(self.base_dir):
                return 0
            with self._connect() as conn:
                references = {Path(row[0]) for row in conn.execute("SELECT obs_npz_path FROM runs")}
            # Retain the iterator between bounded passes so referenced entries at
            # the start of a large directory cannot starve later orphan archives.
            if self._orphan_scan is None:
                self._orphan_scan = os.scandir(self.obs_dir)
            for _ in range(limit):
                try:
                    entry = next(self._orphan_scan)
                except StopIteration:
                    self._orphan_scan.close()
                    self._orphan_scan = None
                    break
                path = Path(entry.path)
                if path in references or not re.fullmatch(
                    r"[A-Za-z0-9_.-]+_[0-9a-f]{10}--[0-9a-f]{32}\.(npz|tmp)", path.name
                ):
                    continue
                try:
                    check_cleanup_path(str(path), (self.obs_dir,), (".npz", ".tmp"))
                    path.unlink(missing_ok=True)
                except (OSError, UnsafeSourcePathError):
                    continue
                removed += 1
        return removed

    def save_attributions(self, attributions: list[PerformanceAttribution]) -> None:
        if not attributions:
            return
        target_ids = sorted({a.target_run_id for a in attributions})
        cited_ids = [
            rid for attr in attributions for rid in (attr.target_run_id, *attr.reference_run_ids)
        ]
        with lifecycle_operation_lock(self.base_dir):
            assert_runs_not_deleting(self.base_dir, cited_ids)
            with self._write_tx() as conn:
                for tid in target_ids:
                    conn.execute("DELETE FROM attributions WHERE target_run_id = ?", (tid,))
                for attr in attributions:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO attributions (
                            attribution_id, target_run_id, comparability_key,
                            segment_id, rank, payload_json
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            attr.attribution_id,
                            attr.target_run_id,
                            attr.comparability_key,
                            attr.segment_id,
                            attr.rank,
                            attr.model_dump_json(),
                        ),
                    )

    def list_attributions(self, target_run_id: str) -> list[PerformanceAttribution]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT payload_json FROM attributions WHERE target_run_id = ?",
                (target_run_id,),
            ).fetchall()
        return [PerformanceAttribution.model_validate_json(r["payload_json"]) for r in rows]

    def save_track_snapshot(
        self,
        snapshot_id: str,
        track: TrackGeometry,
        segments: list[TrackSegment],
        reference_run_ids: list[str],
        *,
        owner_run_id: str | None = None,
    ) -> None:
        """Persist exact TrackGeometry and partitioned TrackSegments used in an analysis."""
        line_run_ids = [rid for line in track.valid_lines for rid in line.run_ids]
        cited_ids = [
            *([owner_run_id] if owner_run_id is not None else []),
            *reference_run_ids,
            *line_run_ids,
        ]
        payload = {
            "owner_run_id": owner_run_id,
            "map_or_seed": track.map_or_seed,
            "comparability_key": track.comparability_key,
            "s_grid_m": track.s_grid_m.tolist(),
            "centerline_points": track.centerline_points.tolist(),
            "tangents": track.tangents.tolist(),
            "normals": track.normals.tolist(),
            "corridor_half_width_m": track.corridor_half_width_m.tolist(),
            "curvature": track.curvature.tolist(),
            "signed_curvature": track.signed_curvature.tolist(),
            "surfaces": list(track.surfaces),
            "provenance": track.provenance.model_dump(mode="json"),
            "valid_lines": [
                {
                    "line_id": line.line_id,
                    "run_ids": list(line.run_ids),
                    "s_grid_m": line.s_grid_m.tolist(),
                    "points": line.points.tolist(),
                    "lateral_offsets_vs_track_m": line.lateral_offsets_vs_track_m.tolist(),
                    "t_ms": line.t_ms.tolist(),
                    "speed_ms": line.speed_ms.tolist(),
                    "steer": line.steer.tolist(),
                    "throttle": line.throttle.tolist(),
                    "brake": line.brake.tolist(),
                    "slip": line.slip.tolist(),
                    "gear": line.gear.tolist(),
                    "total_time_ms": line.total_time_ms,
                }
                for line in track.valid_lines
            ],
            "segments": [seg.model_dump(mode="json") for seg in segments],
        }
        with lifecycle_operation_lock(self.base_dir):
            assert_runs_not_deleting(self.base_dir, cited_ids)
            with self._write_tx() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO track_snapshots (
                        snapshot_id, comparability_key, reference_run_ids_json, payload_json
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (
                        snapshot_id,
                        track.comparability_key,
                        json.dumps(reference_run_ids),
                        json.dumps(payload),
                    ),
                )

    def snapshot_reference_ids(self, snapshot_id: str) -> list[str]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT reference_run_ids_json FROM track_snapshots WHERE snapshot_id = ?",
                (snapshot_id,),
            ).fetchone()
        return json.loads(row[0]) if row else []

    def load_track_snapshot(
        self, snapshot_id: str, *, eligible_reference_run_ids: set[str] | None = None
    ) -> tuple[TrackGeometry, list[TrackSegment]]:
        """Reload persisted TrackGeometry and TrackSegments for deterministic verification."""
        from vektor.alignment.segments import TrackSegment
        from vektor.alignment.track_geometry import ReferenceLine, TrackGeometry

        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json, reference_run_ids_json FROM track_snapshots "
                "WHERE snapshot_id = ?",
                (snapshot_id,),
            ).fetchone()
        if row is None:
            raise KeyError(f"Track snapshot '{snapshot_id}' not found")
        raw = json.loads(row["payload_json"])
        if eligible_reference_run_ids is not None:
            citations = set(json.loads(row["reference_run_ids_json"]))
            for line in raw["valid_lines"]:
                citations.update(line["run_ids"])
            if not citations or not citations <= eligible_reference_run_ids:
                raise KeyError(f"Track snapshot '{snapshot_id}' has ineligible references")
        valid_lines = tuple(
            ReferenceLine(
                line_id=str(line["line_id"]),
                run_ids=tuple(line["run_ids"]),
                s_grid_m=np.asarray(line["s_grid_m"], dtype=np.float64),
                points=np.asarray(line["points"], dtype=np.float64),
                lateral_offsets_vs_track_m=np.asarray(
                    line["lateral_offsets_vs_track_m"], dtype=np.float64
                ),
                t_ms=np.asarray(line["t_ms"], dtype=np.float64),
                speed_ms=np.asarray(line["speed_ms"], dtype=np.float64),
                steer=np.asarray(line["steer"], dtype=np.float64),
                throttle=np.asarray(line["throttle"], dtype=np.float64),
                brake=np.asarray(line["brake"], dtype=np.float64),
                slip=np.asarray(line["slip"], dtype=np.float64),
                gear=np.asarray(line["gear"], dtype=np.float64),
                total_time_ms=float(line["total_time_ms"]),
            )
            for line in raw["valid_lines"]
        )
        track = TrackGeometry(
            map_or_seed=str(raw["map_or_seed"]),
            comparability_key=str(raw["comparability_key"]),
            s_grid_m=np.asarray(raw["s_grid_m"], dtype=np.float64),
            centerline_points=np.asarray(raw["centerline_points"], dtype=np.float64),
            tangents=np.asarray(raw["tangents"], dtype=np.float64),
            normals=np.asarray(raw["normals"], dtype=np.float64),
            corridor_half_width_m=np.asarray(raw["corridor_half_width_m"], dtype=np.float64),
            curvature=np.asarray(raw["curvature"], dtype=np.float64),
            signed_curvature=np.asarray(raw["signed_curvature"], dtype=np.float64),
            surfaces=tuple(raw["surfaces"]),
            valid_lines=valid_lines,
            provenance=Provenance.model_validate(raw["provenance"]),
        )
        segments = [TrackSegment.model_validate(s) for s in raw["segments"]]
        return track, segments

    def save_hypothesis(self, hypothesis: CoachingHypothesis) -> None:
        with lifecycle_operation_lock(self.base_dir):
            if hypothesis.status in _TERMINAL_HYPOTHESIS_STATUSES:
                stack = _VERDICT_GRANT_STACK.get()
                if not stack:
                    raise ValueError(
                        "Terminal hypothesis verdicts cannot be persisted directly; "
                        "use verify_hypothesis_on_runs() -> evaluate_hypothesis()."
                    )
                grant = stack[-1]
                if grant.consumed:
                    raise ValueError("Verification verdict grant has already been consumed.")
                # Mark consumed immediately so failed checks or TX errors never leave it reusable.
                grant.consumed = True
                if (
                    grant.db_path != self.db_path.resolve()
                    or hypothesis is not grant.hypothesis
                    or hypothesis.hypothesis_id != grant.hypothesis_id
                    or hypothesis.status != grant.status
                    or not _has_valid_evaluation_summary(hypothesis.evaluation_summary)
                ):
                    raise ValueError("Terminal hypothesis verdict failed provenance verification.")

            assert_runs_not_deleting(
                self.base_dir, [*hypothesis.baseline_run_ids, *hypothesis.followup_run_ids]
            )
            with self._write_tx() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO hypotheses (
                        hypothesis_id, comparability_key, segment_id, status, payload_json
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        hypothesis.hypothesis_id,
                        hypothesis.comparability_key,
                        hypothesis.segment_id,
                        hypothesis.status.value,
                        hypothesis.model_dump_json(),
                    ),
                )

    def load_hypothesis(self, hypothesis_id: str) -> CoachingHypothesis:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM hypotheses WHERE hypothesis_id = ?",
                (hypothesis_id,),
            ).fetchone()
        if row is None:
            raise KeyError(f"Hypothesis '{hypothesis_id}' not found")
        return CoachingHypothesis.model_validate_json(row["payload_json"])

    def list_hypotheses(self, *, comparability_key: str | None = None) -> list[CoachingHypothesis]:
        sql = "SELECT payload_json FROM hypotheses"
        params: list[Any] = []
        if comparability_key is not None:
            sql += " WHERE comparability_key = ?"
            params.append(comparability_key)
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [CoachingHypothesis.model_validate_json(r["payload_json"]) for r in rows]

    def save_public_source(
        self, source_id: str, policy: PublicSourcePolicy, artifact_path: Path
    ) -> None:
        with self._write_tx() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO public_sources (
                    source_id, origin_url, license_name,
                    ml_training_allowed, artifact_path, policy_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    source_id,
                    policy.origin_url,
                    policy.license_name,
                    1 if policy.ml_training_allowed else 0,
                    str(artifact_path),
                    policy.model_dump_json(),
                ),
            )

    def list_public_sources(self) -> list[PublicSourcePolicy]:
        with self._connect() as conn:
            rows = conn.execute("SELECT policy_json FROM public_sources").fetchall()
        return [PublicSourcePolicy.model_validate_json(r["policy_json"]) for r in rows]

    def set_run_reference(self, run_id: str, is_reference: bool) -> CanonicalRun:
        """Toggle a persisted run's reference flag non-retroactively under lifecycle lock."""
        flag = bool(is_reference)
        with lifecycle_operation_lock(self.base_dir):
            assert_runs_not_deleting(self.base_dir, [run_id])
            with self._write_tx() as conn:
                row = conn.execute(
                    "SELECT context_json FROM runs WHERE run_id = ?", (run_id,)
                ).fetchone()
                if row is None:
                    raise KeyError(f"Run '{run_id}' not found in LocalRunStore")
                ctx = RunContext.model_validate_json(row["context_json"])
                updated_ctx = ctx.model_copy(update={"is_reference": flag})
                conn.execute(
                    "UPDATE runs SET is_reference = ?, context_json = ? WHERE run_id = ?",
                    (1 if flag else 0, updated_ctx.model_dump_json(), run_id),
                )
            return self.load_run(run_id)

    def _execute_delete_run_tx(
        self, conn: sqlite3.Connection, run_id: str, *, force: bool
    ) -> DeleteRunReport:
        """Execute transactional run deletion, cascade/pruning, and terminal invalidation."""
        run_row = conn.execute(
            "SELECT run_id, is_reference, obs_npz_path FROM runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if run_row is None:
            return DeleteRunReport(deleted=False, run_id=run_id, obs_npz_path=None)

        is_reference = bool(run_row["is_reference"])
        obs_npz_path = str(run_row["obs_npz_path"]) if run_row["obs_npz_path"] else None

        if is_reference and not force:
            attr_rows = conn.execute(
                "SELECT attribution_id, target_run_id, payload_json "
                "FROM attributions WHERE target_run_id != ? ORDER BY attribution_id ASC",
                (run_id,),
            ).fetchall()
            citing_attrs = [
                str(r["attribution_id"])
                for r in attr_rows
                if run_id
                in PerformanceAttribution.model_validate_json(r["payload_json"]).reference_run_ids
            ]

            target_own_attrs = {
                str(r["attribution_id"])
                for r in conn.execute(
                    "SELECT attribution_id FROM attributions WHERE target_run_id = ?",
                    (run_id,),
                ).fetchall()
            }
            all_hyps = [
                CoachingHypothesis.model_validate_json(h["payload_json"])
                for h in conn.execute("SELECT payload_json FROM hypotheses").fetchall()
            ]
            external_cited_snaps = {
                h.track_snapshot_id
                for h in all_hyps
                if h.track_snapshot_id is not None
                and (
                    h.attribution_id not in target_own_attrs
                    or any(bid != run_id for bid in h.baseline_run_ids)
                )
            }

            snap_rows = conn.execute(
                "SELECT snapshot_id, comparability_key, reference_run_ids_json, payload_json "
                "FROM track_snapshots ORDER BY snapshot_id ASC"
            ).fetchall()
            citing_snaps: list[str] = []
            for s in snap_rows:
                snap_id = str(s["snapshot_id"])
                snap_comp_key = str(s["comparability_key"])
                ref_ids = [str(x) for x in json.loads(s["reference_run_ids_json"])]
                payload = json.loads(s["payload_json"])
                line_run_ids = {
                    str(rid)
                    for line in payload.get("valid_lines", [])
                    for rid in line.get("run_ids", [])
                }
                if run_id not in ref_ids and run_id not in line_run_ids:
                    continue
                ownership = _classify_snapshot_ownership(snap_id, snap_comp_key, payload, run_id)
                if ownership in ("other", "unknown") or snap_id in external_cited_snaps:
                    citing_snaps.append(snap_id)

            if citing_attrs or citing_snaps:
                raise ReferenceCitationError(
                    f"Reference run '{run_id}' is cited by attributions={citing_attrs} "
                    f"and snapshots={citing_snaps}; re-run with force=True to prune/cascade."
                )

        target_attr_rows = conn.execute(
            "SELECT attribution_id FROM attributions "
            "WHERE target_run_id = ? ORDER BY attribution_id ASC",
            (run_id,),
        ).fetchall()
        deleted_attr_ids: set[str] = {str(r["attribution_id"]) for r in target_attr_rows}

        # Execute primary target deletes first so mid-tx parse failures roll back atomically.
        conn.execute("DELETE FROM attributions WHERE target_run_id = ?", (run_id,))
        conn.execute("DELETE FROM runs WHERE run_id = ?", (run_id,))

        updated_attribution_ids: list[str] = []
        cascaded_attribution_ids: list[str] = []
        pruned_attr_ids: set[str] = set()
        surviving_attrs = conn.execute(
            "SELECT attribution_id, payload_json FROM attributions ORDER BY attribution_id ASC"
        ).fetchall()
        for row in surviving_attrs:
            attr = PerformanceAttribution.model_validate_json(row["payload_json"])
            if run_id not in attr.reference_run_ids:
                continue
            remaining_refs = [rid for rid in attr.reference_run_ids if rid != run_id]
            if not remaining_refs:
                conn.execute(
                    "DELETE FROM attributions WHERE attribution_id = ?",
                    (attr.attribution_id,),
                )
                deleted_attr_ids.add(attr.attribution_id)
                cascaded_attribution_ids.append(attr.attribution_id)
            else:
                updated_attr = attr.model_copy(
                    update={
                        "reference_run_ids": remaining_refs,
                        "provenance": _append_provenance_note(
                            attr.provenance, f"reference_pruned:{run_id}"
                        ),
                    }
                )
                conn.execute(
                    "UPDATE attributions SET payload_json = ? WHERE attribution_id = ?",
                    (updated_attr.model_dump_json(), attr.attribution_id),
                )
                updated_attribution_ids.append(attr.attribution_id)
                pruned_attr_ids.add(attr.attribution_id)

        snap_rows = conn.execute(
            "SELECT snapshot_id, comparability_key, reference_run_ids_json, payload_json "
            "FROM track_snapshots ORDER BY snapshot_id ASC"
        ).fetchall()
        snap_plans: list[
            tuple[
                str,
                Literal["owned", "other", "unknown"],
                bool,
                bool,
                list[str],
                dict[str, Any],
            ]
        ] = []
        unconditional_deleted_snaps: set[str] = set()
        for srow in snap_rows:
            snap_id = str(srow["snapshot_id"])
            snap_comp_key = str(srow["comparability_key"])
            ref_ids = [str(x) for x in json.loads(srow["reference_run_ids_json"])]
            payload = json.loads(srow["payload_json"])
            ownership = _classify_snapshot_ownership(snap_id, snap_comp_key, payload, run_id)

            refs_removed = any(rid == run_id for rid in ref_ids)
            remaining_refs = [rid for rid in ref_ids if rid != run_id]
            raw_lines = payload.get("valid_lines", [])
            pruned_lines: list[dict[str, Any]] = []
            lines_removed = False
            for line in raw_lines:
                line_runs = [str(rid) for rid in line.get("run_ids", [])]
                kept_runs = [rid for rid in line_runs if rid != run_id]
                if len(kept_runs) != len(line_runs):
                    lines_removed = True
                if kept_runs:
                    pruned_lines.append({**line, "run_ids": kept_runs})

            changed = refs_removed or lines_removed
            became_empty = changed and ((len(remaining_refs) == 0) or (len(pruned_lines) == 0))
            allow_empty_delete = became_empty and (ownership == "owned" or force)
            if allow_empty_delete:
                unconditional_deleted_snaps.add(snap_id)
            updated_payload = {**payload, "valid_lines": pruned_lines} if lines_removed else payload
            snap_plans.append(
                (snap_id, ownership, changed, allow_empty_delete, remaining_refs, updated_payload)
            )

        hyp_rows = conn.execute(
            "SELECT hypothesis_id, payload_json FROM hypotheses ORDER BY hypothesis_id ASC"
        ).fetchall()
        cascaded_hypothesis_ids: list[str] = []
        surviving_hyps: list[CoachingHypothesis] = []
        surviving_cited_snaps: set[str] = set()
        for hrow in hyp_rows:
            hyp = CoachingHypothesis.model_validate_json(hrow["payload_json"])
            remaining_baselines = [rid for rid in hyp.baseline_run_ids if rid != run_id]
            if hyp.attribution_id in deleted_attr_ids or not remaining_baselines:
                cascaded_hypothesis_ids.append(hyp.hypothesis_id)
                continue
            if hyp.track_snapshot_id and hyp.track_snapshot_id not in unconditional_deleted_snaps:
                surviving_cited_snaps.add(hyp.track_snapshot_id)
            surviving_hyps.append(hyp)

        deleted_snapshot_ids: list[str] = []
        updated_snapshot_ids: list[str] = []
        deleted_snap_set: set[str] = set()
        pruned_snap_set: set[str] = set()
        for (
            snap_id,
            ownership,
            changed,
            allow_empty_delete,
            rem_refs,
            updated_payload,
        ) in snap_plans:
            orphan_target_snap = (ownership == "owned") and (snap_id not in surviving_cited_snaps)
            if allow_empty_delete or orphan_target_snap:
                conn.execute("DELETE FROM track_snapshots WHERE snapshot_id = ?", (snap_id,))
                deleted_snapshot_ids.append(snap_id)
                deleted_snap_set.add(snap_id)
            elif changed:
                conn.execute(
                    "UPDATE track_snapshots SET reference_run_ids_json = ?, payload_json = ? "
                    "WHERE snapshot_id = ?",
                    (json.dumps(rem_refs), json.dumps(updated_payload), snap_id),
                )
                updated_snapshot_ids.append(snap_id)
                pruned_snap_set.add(snap_id)

        for hid in cascaded_hypothesis_ids:
            conn.execute("DELETE FROM hypotheses WHERE hypothesis_id = ?", (hid,))

        pruned_hypothesis_ids: list[str] = []
        invalidated_hypothesis_ids: list[str] = []
        for hyp in surviving_hyps:
            new_baselines = [rid for rid in hyp.baseline_run_ids if rid != run_id]
            deleted_followup = run_id in hyp.followup_run_ids
            baseline_shrank = new_baselines != hyp.baseline_run_ids
            removed_evidence = [
                eid for eid in hyp.provenance.evidence_refs if eid in deleted_attr_ids
            ]
            new_evidence = [
                eid for eid in hyp.provenance.evidence_refs if eid not in deleted_attr_ids
            ]
            new_snap_id = (
                None if hyp.track_snapshot_id in deleted_snap_set else hyp.track_snapshot_id
            )
            backing_attr_affected = hyp.attribution_id in pruned_attr_ids
            backing_snap_affected = (hyp.track_snapshot_id in pruned_snap_set) or (
                hyp.track_snapshot_id in deleted_snap_set
            )
            evidence_affected = (
                deleted_followup
                or baseline_shrank
                or bool(removed_evidence)
                or backing_attr_affected
                or backing_snap_affected
            )

            if hyp.status in _TERMINAL_HYPOTHESIS_STATUSES and evidence_affected:
                updated_prov = hyp.provenance.model_copy(update={"evidence_refs": new_evidence})
                if removed_evidence:
                    updated_prov = _append_provenance_note(
                        updated_prov, f"pruned_evidence_refs:{','.join(removed_evidence)}"
                    )
                updated_prov = _append_provenance_note(
                    updated_prov,
                    f"verdict_invalidated:{hyp.status.value}:deleted_run:{run_id}",
                )
                updated_hyp = hyp.model_copy(
                    update={
                        "status": HypothesisStatus.PROPOSED,
                        "baseline_run_ids": new_baselines,
                        "followup_run_ids": [],
                        "track_snapshot_id": new_snap_id,
                        "evaluation_summary": {},
                        "provenance": updated_prov,
                    }
                )
                conn.execute(
                    "UPDATE hypotheses SET status = ?, payload_json = ? WHERE hypothesis_id = ?",
                    (updated_hyp.status.value, updated_hyp.model_dump_json(), hyp.hypothesis_id),
                )
                invalidated_hypothesis_ids.append(hyp.hypothesis_id)
                continue

            new_followups = [rid for rid in hyp.followup_run_ids if rid != run_id]
            non_terminal_changed = (
                baseline_shrank
                or new_followups != hyp.followup_run_ids
                or bool(removed_evidence)
                or new_snap_id != hyp.track_snapshot_id
            )
            if not non_terminal_changed:
                continue

            updated_prov = hyp.provenance.model_copy(update={"evidence_refs": new_evidence})
            if removed_evidence:
                updated_prov = _append_provenance_note(
                    updated_prov, f"pruned_evidence_refs:{','.join(removed_evidence)}"
                )
            updated_hyp = hyp.model_copy(
                update={
                    "baseline_run_ids": new_baselines,
                    "followup_run_ids": new_followups,
                    "track_snapshot_id": new_snap_id,
                    "provenance": updated_prov,
                }
            )
            conn.execute(
                "UPDATE hypotheses SET status = ?, payload_json = ? WHERE hypothesis_id = ?",
                (updated_hyp.status.value, updated_hyp.model_dump_json(), hyp.hypothesis_id),
            )
            pruned_hypothesis_ids.append(hyp.hypothesis_id)

        return DeleteRunReport(
            deleted=True,
            run_id=run_id,
            obs_npz_path=obs_npz_path,
            cascaded_hypothesis_ids=tuple(dict.fromkeys(cascaded_hypothesis_ids)),
            pruned_hypothesis_ids=tuple(dict.fromkeys(pruned_hypothesis_ids)),
            invalidated_hypothesis_ids=tuple(dict.fromkeys(invalidated_hypothesis_ids)),
            updated_snapshot_ids=tuple(dict.fromkeys(updated_snapshot_ids)),
            deleted_snapshot_ids=tuple(dict.fromkeys(deleted_snapshot_ids)),
            updated_attribution_ids=tuple(dict.fromkeys(updated_attribution_ids)),
            cascaded_attribution_ids=tuple(dict.fromkeys(cascaded_attribution_ids)),
        )

    def delete_run(self, run_id: str, *, force: bool = False) -> DeleteRunReport:
        """Delete a run under lifecycle lock and cascade or prune all dependent store records."""
        with lifecycle_operation_lock(self.base_dir), self._write_tx() as conn:
            return self._execute_delete_run_tx(conn, run_id, force=force)

    def _delete_run_staged_recovery(self, run_id: str, *, force: bool = False) -> DeleteRunReport:
        """Private Stage 2 deletion path enforcing execution lock, lifecycle lock, and outbox."""
        if not is_delete_execution_lock_held(self.base_dir):
            raise RuntimeError(
                "Staged deletion recovery requires current thread to hold delete_execution_lock"
            )
        if not is_run_pending_delete_outbox(self.base_dir, run_id):
            raise RuntimeError(
                f"Staged deletion recovery refused: '{run_id}' has no active pending_deletes row"
            )
        with lifecycle_operation_lock(self.base_dir):
            if not is_run_pending_delete_outbox(self.base_dir, run_id):
                raise RuntimeError(
                    f"Staged deletion recovery aborted: '{run_id}' outbox disappeared under lock"
                )
            with self._write_tx() as conn:
                return self._execute_delete_run_tx(conn, run_id, force=force)

    def transition_hypothesis_status(
        self,
        hypothesis_id: str,
        to_status: HypothesisStatus,
        *,
        allowed_from: set[HypothesisStatus] | None = None,
    ) -> CoachingHypothesis:
        """Transition a hypothesis strictly between non-terminal lifecycle statuses."""
        if to_status in _TERMINAL_HYPOTHESIS_STATUSES:
            raise ValueError(
                f"Terminal hypothesis verdict '{to_status.value}' cannot be set directly; "
                "use verify_hypothesis_on_runs() -> evaluate_hypothesis()."
            )
        with lifecycle_operation_lock(self.base_dir), self._write_tx() as conn:
            row = conn.execute(
                "SELECT payload_json FROM hypotheses WHERE hypothesis_id = ?",
                (hypothesis_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"Hypothesis '{hypothesis_id}' not found")
            hyp = CoachingHypothesis.model_validate_json(row["payload_json"])
            if allowed_from is not None and hyp.status not in allowed_from:
                allowed_desc = ", ".join(sorted(s.value for s in allowed_from))
                raise HypothesisTransitionConflictError(
                    f"Cannot transition hypothesis '{hypothesis_id}' from "
                    f"'{hyp.status.value}' to '{to_status.value}' (allowed: {allowed_desc})"
                )
            if to_status == HypothesisStatus.TESTING:
                assert_runs_not_deleting(
                    self.base_dir, [*hyp.baseline_run_ids, *hyp.followup_run_ids]
                )
            updated = hyp.model_copy(update={"status": to_status})
            conn.execute(
                "UPDATE hypotheses SET status = ?, payload_json = ? WHERE hypothesis_id = ?",
                (updated.status.value, updated.model_dump_json(), hypothesis_id),
            )
            return updated

    def get_player_weakness_summary(
        self,
        *,
        player_id: str,
        comparability_key: str,
        excluded_run_ids: set[str] | None = None,
    ) -> dict[str, dict[str, float | int]]:
        """Aggregate recurring factor counts and median deficit per segment across history."""
        runs = self.list_runs(
            comparability_key=comparability_key, is_reference=False, player_id=player_id
        )
        summary: dict[str, dict[str, float | int]] = {}
        for run in runs:
            if excluded_run_ids and run.run_id in excluded_run_ids:
                continue
            for attr in self.list_attributions(run.run_id):
                if attr.rank != 1:
                    continue
                key = f"{attr.segment_id}:{attr.primary_factor.value}"
                entry = summary.setdefault(
                    key,
                    {"count": 0, "total_median_deficit_ms": 0.0, "latest_confidence": 0.0},
                )
                entry["count"] = int(entry["count"]) + 1
                prev_tot = float(entry["total_median_deficit_ms"])
                entry["total_median_deficit_ms"] = prev_tot + attr.deficit_ms_median
                entry["latest_confidence"] = attr.provenance.confidence
        return summary
