"""Rebuildable analytical mirror, synchronized under the source lifecycle fence."""

from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import stat
from contextlib import ExitStack, closing
from pathlib import Path
from typing import Any
from zipfile import BadZipFile

import numpy as np

from vektor.core.schema import CanonicalRun, RunContext
from vektor.intelligence.schema import IndexReport, ensure_intelligence_schema
from vektor.practice.fingerprint import compute_canonical_telemetry_sha256
from vektor.practice.tombstones import TombstoneReadinessError, lifecycle_operation_lock
from vektor.storage.comparability import assert_comparability_ready
from vektor.storage.store import LocalRunStore


def _read_connection(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("BEGIN")
    return conn


def _snapshot_projection(run: CanonicalRun, raw: dict[str, Any]) -> tuple[Any, list[Any]]:
    from vektor.alignment.segments import TrackSegment, compute_segment_outcomes
    from vektor.alignment.spatial import align_run_to_track
    from vektor.alignment.track_geometry import ReferenceLine, TrackGeometry
    from vektor.core.schema import Provenance

    array_keys = {
        "s_grid_m",
        "centerline_points",
        "tangents",
        "normals",
        "corridor_half_width_m",
        "curvature",
        "signed_curvature",
    }
    track = TrackGeometry(
        **{k: np.asarray(raw[k], dtype=float) for k in array_keys},
        map_or_seed=raw["map_or_seed"],
        comparability_key=raw["comparability_key"],
        surfaces=tuple(raw["surfaces"]),
        provenance=Provenance.model_validate(raw["provenance"]),
        valid_lines=tuple(
            ReferenceLine(
                **{
                    k: tuple(v)
                    if k == "run_ids"
                    else v
                    if k in {"line_id", "total_time_ms"}
                    else np.asarray(v, dtype=float)
                    for k, v in line.items()
                }
            )
            for line in raw["valid_lines"]
        ),
    )
    aligned = align_run_to_track(run, track)
    segments = [TrackSegment.model_validate(s) for s in raw["segments"]]
    outcomes = compute_segment_outcomes(run, aligned, segments)
    return aligned, outcomes


def _upsert(conn: sqlite3.Connection, table: str, values: dict[str, Any]) -> None:
    columns = list(values)
    conn.execute(
        f"INSERT OR REPLACE INTO {table} ({','.join(columns)}) "
        f"VALUES ({','.join('?' for _ in columns)})",
        list(values.values()),
    )


def _invalidate(conn: sqlite3.Connection, run_id: str) -> None:
    """Use exact JSON membership, never substring matching of arbitrary run IDs."""
    row = conn.execute(
        "SELECT comparability_key FROM intel_runs WHERE run_id=?", (run_id,)
    ).fetchone()
    conn.execute(
        "UPDATE intel_models SET stale=1, invalidated_reason='source_run_changed' "
        "WHERE EXISTS (SELECT 1 FROM json_each(training_run_ids_json) WHERE value=?)",
        (run_id,),
    )
    conn.execute(
        "UPDATE intel_insights SET stale=1 WHERE EXISTS "
        "(SELECT 1 FROM json_each(supporting_run_ids_json) WHERE value=?)",
        (run_id,),
    )
    conn.execute("UPDATE intel_anomalies SET stale=1 WHERE run_id=?", (run_id,))
    if row:
        # Baselines have no run manifest: conservatively invalidate the context.
        conn.execute("UPDATE intel_baselines SET stale=1 WHERE comparability_key=?", (row[0],))


def _purge(conn: sqlite3.Connection, run_id: str) -> None:
    _invalidate(conn, run_id)
    conn.execute("DELETE FROM intel_segments WHERE run_id=?", (run_id,))
    conn.execute("DELETE FROM intel_runs WHERE run_id=?", (run_id,))
    conn.execute("DELETE FROM intel_meta WHERE key=?", (f"indexer_archive:{run_id}",))
    conn.execute(
        "DELETE FROM intel_hypotheses WHERE EXISTS "
        "(SELECT 1 FROM json_each(baseline_run_ids_json) WHERE value=?) OR EXISTS "
        "(SELECT 1 FROM json_each(followup_run_ids_json) WHERE value=?)",
        (run_id, run_id),
    )


class IntelligenceIndexer:
    """Read sources without constructing stores (which initialize source schemas)."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir).resolve()
        self.db_path = self.base_dir / "intelligence.db"
        self.base_dir.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            ensure_intelligence_schema(conn)

    def sync_incremental(self) -> IndexReport:
        report = IndexReport()
        with lifecycle_operation_lock(self.base_dir), ExitStack() as stack:
            # Legacy case-folded map buckets must be migrated explicitly before
            # any analytical read can reuse their derived joins or mirror rows.
            assert_comparability_ready(self.base_dir)
            curations: dict[str, str] = {}
            blocked: set[str] = set()
            tombstone_hashes: set[tuple[str, str]] = set()
            sessions: dict[str, dict[str, Any]] = {}
            practice_path = self.base_dir / "practice.db"
            try:
                practice_stat = practice_path.lstat()
            except FileNotFoundError:
                practice_stat = None
            if practice_stat is not None:
                try:
                    if not stat.S_ISREG(practice_stat.st_mode):
                        raise TombstoneReadinessError("practice.db must be a regular file")
                    practice = stack.enter_context(closing(_read_connection(practice_path)))
                    curations = dict(
                        practice.execute("SELECT run_id,curation_status FROM run_curations")
                    )
                    blocked = {r[0] for r in practice.execute("SELECT run_id FROM pending_deletes")}
                    for row in practice.execute(
                        "SELECT * FROM deleted_tombstones WHERE status='active'"
                    ):
                        blocked.add(row["run_id"])
                        if row["telemetry_sha256"]:
                            tombstone_hashes.add(
                                (row["comparability_key"], row["telemetry_sha256"])
                            )
                    sessions = {
                        r["run_id"]: dict(r)
                        for r in practice.execute(
                            "SELECT sr.run_id,s.session_id,s.title FROM session_runs sr "
                            "JOIN practice_sessions s ON sr.session_id=s.session_id"
                        )
                    }
                except sqlite3.Error as exc:
                    raise TombstoneReadinessError(f"Analytical snapshot refused: {exc}") from exc
            blocked.update(rid for rid, status in curations.items() if status != "active")
            target = stack.enter_context(closing(sqlite3.connect(self.db_path)))
            stack.enter_context(target)
            target.execute("BEGIN IMMEDIATE")
            source_path = self.base_dir / "vektor.db"
            source = (
                stack.enter_context(closing(_read_connection(source_path)))
                if source_path.exists()
                else None
            )
            rows = source.execute("SELECT * FROM runs ORDER BY run_id").fetchall() if source else []
            attrs: dict[str, list[dict[str, Any]]] = {}
            snapshots: list[dict[str, Any]] = []
            if source:
                for row in source.execute("SELECT target_run_id,payload_json FROM attributions"):
                    attrs.setdefault(row[0], []).append(json.loads(row[1]))
                snapshots = [
                    json.loads(r[0])
                    for r in source.execute(
                        "SELECT payload_json FROM track_snapshots ORDER BY snapshot_id"
                    )
                ]
            kept: set[str] = set()
            for row in rows:
                rid = row["run_id"]
                if rid in blocked:
                    report.skipped_runs += 1
                    continue
                path = Path(row["obs_npz_path"])
                if not path.is_absolute():
                    path = self.base_dir / path
                # A corrupted/escaped archive cannot leave an old row visible.
                try:
                    if not path.resolve().is_relative_to(self.base_dir):
                        raise ValueError("Observation archive escapes base directory")
                    archive = path.read_bytes()
                    context = RunContext.model_validate_json(row["context_json"])
                    comp_key = context.comparability_key()
                    run_attrs = sorted(attrs.get(rid, []), key=lambda a: a["attribution_id"])
                    session = sessions.get(rid, {})
                    snapshot = next(
                        (
                            s
                            for s in snapshots
                            if s.get("owner_run_id") == rid
                            and s["comparability_key"] == comp_key
                            and not any(set(line["run_ids"]) & blocked for line in s["valid_lines"])
                        ),
                        None,
                    )
                    digest = hashlib.sha256(
                        json.dumps(
                            [dict(row), run_attrs, session, snapshot, comp_key], sort_keys=True
                        ).encode()
                        + archive
                    ).hexdigest()
                    old = target.execute(
                        "SELECT source_digest FROM intel_runs WHERE run_id=?", (rid,)
                    ).fetchone()
                    cache_key = f"indexer_archive:{rid}"
                    cached = target.execute(
                        "SELECT value FROM intel_meta WHERE key=?", (cache_key,)
                    ).fetchone()
                    fingerprint = None
                    if cached and old and old[0] == digest:
                        try:
                            verified = json.loads(cached[0])
                            if verified["source_digest"] == digest:
                                fingerprint = verified["telemetry_sha256"]
                        except (ValueError, KeyError, TypeError):
                            pass
                    # Hash actual bytes on every sync so same-size out-of-band edits
                    # cannot hide behind timestamps. Reuse the verified canonical
                    # fingerprint only when archive AND source metadata match.
                    if fingerprint is None:
                        loader = object.__new__(LocalRunStore)
                        loader.obs_dir = self.base_dir / "observations"
                        observations = loader._load_observations_npz(
                            rid, path, json.loads(row["obs_meta_json"])
                        )
                        run = CanonicalRun(
                            run_id=rid,
                            player_id=row["player_id"],
                            context=context,
                            observations=observations,
                            outcome=json.loads(row["outcome_json"]),
                            events=json.loads(row["events_json"]),
                        )
                        fingerprint = compute_canonical_telemetry_sha256(run)
                    if (
                        comp_key,
                        fingerprint,
                    ) in tombstone_hashes:
                        report.skipped_runs += 1
                        continue
                    kept.add(rid)
                    target.execute(
                        "INSERT OR REPLACE INTO intel_meta (key,value) VALUES (?,?)",
                        (
                            cache_key,
                            json.dumps(
                                {
                                    "source_digest": digest,
                                    "telemetry_sha256": fingerprint,
                                }
                            ),
                        ),
                    )
                    if old and old[0] == digest:
                        report.unchanged_runs += 1
                        continue
                    if old:
                        _invalidate(target, rid)
                    with np.load(io.BytesIO(archive), allow_pickle=False) as data:
                        speed = np.asarray(data["speed_ms"], dtype=float)
                        times = np.asarray(data["t_ms"], dtype=float)
                        inputs = json.loads(data["inputs_json"].tobytes())
                        extras = json.loads(data["extras_json"].tobytes())
                    deltas = np.diff(times) / 1000
                    decel = np.divide(
                        -np.diff(speed), deltas, out=np.zeros_like(deltas), where=deltas > 0
                    )
                    slip = [
                        float(e["slip"] if "slip" in e else e["mean_slip"])
                        for e in extras
                        if "slip" in e or "mean_slip" in e
                    ]
                    values = {
                        "run_id": rid,
                        "source_digest": digest,
                        "player_id": row["player_id"],
                        "comparability_key": comp_key,
                        "game": context.game,
                        "ruleset": context.ruleset,
                        "map_or_seed": context.map_or_seed,
                        "map_name": context.map_name,
                        "is_reference": int(context.is_reference),
                        "created_at": row["created_at"],
                        "total_time_ms": run.outcome.total_time_ms,
                        "completed": int(run.outcome.completed),
                        "respawn_count": run.outcome.respawn_count,
                        "valid_run": int(run.outcome.valid_run),
                        "curation_status": "active",
                        "inferred_wall_impact_count": sum(
                            e.event_type == "wall_impact"
                            and e.provenance.source in {"derived", "inferred"}
                            for e in run.events
                        ),
                        "session_id": session.get("session_id"),
                        "session_title": session.get("title"),
                        "ml_training_allowed": int(
                            context.public_policy.ml_training_allowed
                            if context.public_policy
                            else not context.is_reference and not context.source_license
                        ),
                        "peak_speed_kmh": float(np.max(speed) * 3.6),
                        "max_decel_mps2": float(max(0, np.max(decel))),
                        "full_throttle_pct": 100
                        * float(np.mean([i.get("throttle", 0) >= 0.99 for i in inputs])),
                        "brake_pct": 100 * float(np.mean([i.get("brake", 0) > 0 for i in inputs])),
                        "mean_slip_all": float(np.mean(slip)) if slip else None,
                        "sample_count": len(speed),
                    }
                    outcomes = run.outcome.segment_outcomes
                    if snapshot:
                        aligned, outcomes = _snapshot_projection(run, snapshot)
                        values.update(
                            alignment_rms_error_m=float(aligned.alignment_rms_error_m),
                            matched_line_id=aligned.matched_line_id,
                        )
                    _upsert(target, "intel_runs", values)
                    target.execute("DELETE FROM intel_segments WHERE run_id=?", (rid,))
                    for segment in outcomes:
                        seg = segment.model_dump(exclude={"metrics", "provenance", "outcome_id"})
                        seg["id"] = segment.outcome_id
                        columns = {
                            r[1] for r in target.execute("PRAGMA table_info(intel_segments)")
                        }
                        seg.update({k: v for k, v in segment.metrics.items() if k in columns})
                        if snapshot:
                            spec = next(
                                s
                                for s in snapshot["segments"]
                                if s["segment_id"] == segment.segment_id
                            )
                            seg["dominant_surface"] = spec["dominant_surface"]
                            idx = int(np.searchsorted(aligned.s_grid_m, segment.s_end_m))
                            seg["cum_delta_at_seg_end_ms"] = float(
                                aligned.cum_delta_ms[min(idx, len(aligned.cum_delta_ms) - 1)]
                            )
                        attr = next(
                            (
                                a
                                for a in run_attrs
                                if a["segment_id"] == segment.segment_id and a["rank"] == 1
                            ),
                            None,
                        )
                        if attr:
                            seg.update(
                                primary_factor=attr["primary_factor"],
                                deficit_ms_median=attr["deficit_ms_median"],
                            )
                        _upsert(target, "intel_segments", seg)
                        report.indexed_segments += 1
                    report.indexed_runs += 1
                except (OSError, ValueError, KeyError, IndexError, BadZipFile, EOFError) as exc:
                    kept.discard(rid)
                    report.errors.append(f"{rid}: {exc}")
            for (rid,) in target.execute("SELECT run_id FROM intel_runs").fetchall():
                if rid not in kept:
                    _purge(target, rid)
                    report.deleted_runs += 1
            # Hypotheses are cheap to refresh and may change without a run update.
            target.execute("DELETE FROM intel_hypotheses")
            if source:
                for row in source.execute("SELECT payload_json FROM hypotheses"):
                    h = json.loads(row[0])
                    if not set(h["baseline_run_ids"] + h["followup_run_ids"]) <= kept:
                        continue
                    fields = {r[1] for r in target.execute("PRAGMA table_info(intel_hypotheses)")}
                    values = {k: v for k, v in h.items() if k in fields}
                    values.update(
                        baseline_run_ids_json=json.dumps(h["baseline_run_ids"]),
                        followup_run_ids_json=json.dumps(h["followup_run_ids"]),
                    )
                    _upsert(target, "intel_hypotheses", values)
        return report

    def handle_run_curated(self, run_id: str, curation_status: str) -> None:
        if curation_status not in {"active", "excluded", "deleting"}:
            raise ValueError("Unknown curation status")
        if curation_status == "active":
            self.sync_incremental()
        else:
            self.handle_run_deleted(run_id)

    def handle_run_deleted(self, run_id: str) -> None:
        with (
            lifecycle_operation_lock(self.base_dir),
            closing(sqlite3.connect(self.db_path)) as conn,
            conn,
        ):
            _purge(conn, run_id)

    def reconcile_against_tombstones(self) -> IndexReport:
        return self.sync_incremental()
