"""SQLite + NPZ local storage backend preserving strict on-device privacy."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from runlens.core.schema import (
    CanonicalRun,
    CoachingHypothesis,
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

if TYPE_CHECKING:
    from runlens.alignment.segments import TrackSegment
    from runlens.alignment.track_geometry import TrackGeometry


def default_data_dir() -> Path:
    """Resolve local data directory from RUNLENS_HOME or ~/.runlens."""
    override = os.environ.get("RUNLENS_HOME")
    return Path(override).expanduser() if override else Path.home() / ".runlens"


def _safe_npz_stem(run_id: str) -> str:
    """Sanitize arbitrary run IDs into safe unique filenames inside obs_dir."""
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", run_id).strip(".") or "run"
    digest = hashlib.sha256(run_id.encode("utf-8")).hexdigest()[:10]
    return f"{cleaned[:64]}_{digest}"


class LocalRunStore:
    """Self-contained SQLite + NPZ repository for player history, references, and hypotheses."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = Path(base_dir) if base_dir is not None else default_data_dir()
        self.obs_dir = self.base_dir / "observations"
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.obs_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.base_dir / "runlens.db"
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            with conn:
                yield conn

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

    def _save_observations_npz(self, run: CanonicalRun) -> tuple[Path, dict[str, Any]]:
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

        npz_path = self.obs_dir / f"{_safe_npz_stem(run.run_id)}.npz"
        np.savez_compressed(
            npz_path,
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
        meta = {
            "count": n,
            "provenances": prov_table,
            "obs_ids": [o.obs_id for o in obs],
        }
        return npz_path, meta

    def _load_observations_npz(
        self, run_id: str, npz_path: Path, meta: dict[str, Any]
    ) -> list[RawObservation]:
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

    def save_run(self, run: CanonicalRun) -> None:
        """Persist a canonical run across SQLite metadata and compressed NPZ frames."""
        npz_path, obs_meta = self._save_observations_npz(run)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO runs (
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
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_run(r) for r in rows]

    def save_attributions(self, attributions: list[PerformanceAttribution]) -> None:
        if not attributions:
            return
        target_ids = sorted({a.target_run_id for a in attributions})
        with self._connect() as conn:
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
    ) -> None:
        """Persist exact TrackGeometry and partitioned TrackSegments used in an analysis."""
        payload = {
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
        with self._connect() as conn:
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

    def load_track_snapshot(
        self, snapshot_id: str
    ) -> tuple[TrackGeometry, list[TrackSegment]]:
        """Reload persisted TrackGeometry and TrackSegments for deterministic verification."""
        from runlens.alignment.segments import TrackSegment
        from runlens.alignment.track_geometry import ReferenceLine, TrackGeometry

        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM track_snapshots WHERE snapshot_id = ?",
                (snapshot_id,),
            ).fetchone()
        if row is None:
            raise KeyError(f"Track snapshot '{snapshot_id}' not found")
        raw = json.loads(row["payload_json"])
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
        with self._connect() as conn:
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
        with self._connect() as conn:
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

    def get_player_weakness_summary(
        self, *, player_id: str, comparability_key: str
    ) -> dict[str, dict[str, float | int]]:
        """Aggregate recurring factor counts and median deficit per segment across history."""
        runs = self.list_runs(
            comparability_key=comparability_key, is_reference=False, player_id=player_id
        )
        summary: dict[str, dict[str, float | int]] = {}
        for run in runs:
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
