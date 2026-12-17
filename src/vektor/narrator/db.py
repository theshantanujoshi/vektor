"""Dedicated WAL SQLite persistence (~/.vektor/narrator.db) for M3 narrations."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from vektor.narrator.models import (
    GroundingReport,
    NarrationRecord,
    NarrationScope,
    NarrationStatus,
)
from vektor.watcher.db import configure_wal_sqlite


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


class NarratorStore:
    """Thread/process-safe SQLite store (`~/.vektor/narrator.db`), isolated from M1 `vektor.db`."""

    def __init__(self, base_dir: Path, *, busy_timeout_ms: int = 15000) -> None:
        from vektor.storage.comparability import assert_comparability_ready

        self.base_dir = Path(base_dir)
        self.base_dir.mkdir(parents=True, exist_ok=True)
        assert_comparability_ready(self.base_dir)
        self.db_path = self.base_dir / "narrator.db"
        self.busy_timeout_ms = int(busy_timeout_ms)
        self._init_db()

    @contextmanager
    def _connect(self, *, isolation_level: str | None = "") -> Iterator[sqlite3.Connection]:
        with closing(
            sqlite3.connect(
                self.db_path,
                timeout=self.busy_timeout_ms / 1000.0,
                isolation_level=isolation_level,
            )
        ) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute(f"PRAGMA busy_timeout = {self.busy_timeout_ms}")
            with conn:
                yield conn

    def _init_db(self) -> None:
        configure_wal_sqlite(self.db_path, busy_timeout_ms=self.busy_timeout_ms)
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS narrations (
                    narration_id TEXT PRIMARY KEY,
                    scope TEXT NOT NULL,
                    target_id TEXT NOT NULL,
                    comparability_key TEXT NOT NULL,
                    input_hash TEXT NOT NULL,
                    prompt_version TEXT NOT NULL,
                    validator_version TEXT NOT NULL,
                    model_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    completed_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_narrations_lookup
                    ON narrations(scope, target_id, input_hash, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_narrations_target
                    ON narrations(scope, target_id, created_at DESC);
                """
            )

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> NarrationRecord:
        res: dict[str, Any] = json.loads(row["result_json"])
        grounding_raw = res.get("grounding")
        grounding = (
            GroundingReport.model_validate(grounding_raw) if grounding_raw is not None else None
        )
        return NarrationRecord(
            narration_id=str(row["narration_id"]),
            scope=row["scope"],
            target_id=str(row["target_id"]),
            comparability_key=str(row["comparability_key"]),
            input_hash=str(row["input_hash"]),
            prompt_version=str(row["prompt_version"]),
            validator_version=str(row["validator_version"]),
            model_id=str(row["model_id"]),
            base_url=str(res.get("base_url", "")),
            status=row["status"],
            is_stale=False,
            structured_output=res.get("structured_output"),
            rendered_markdown=str(res.get("rendered_markdown", "")),
            deterministic_markdown=str(res.get("deterministic_markdown", "")),
            grounding=grounding,
            latency_ms=res.get("latency_ms"),
            error_code=res.get("error_code"),
            error_message=res.get("error_message"),
            attempt_count=int(res.get("attempt_count", 0)),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            completed_at=row["completed_at"],
        )

    def enqueue_or_reuse(
        self,
        *,
        scope: NarrationScope,
        target_id: str,
        comparability_key: str,
        input_hash: str,
        prompt_version: str,
        validator_version: str,
        model_id: str,
        base_url: str,
        payload_json: str,
        deterministic_markdown: str,
        request_options: dict[str, Any] | None = None,
        force: bool = False,
    ) -> tuple[NarrationRecord, bool]:
        """Reuse latest queued/running/ready narration for same hash, or enqueue new job.

        Non-ready terminal states (fallback, unavailable, failed) are retryable per M3-STATUS-01.
        """
        now = _utc_now_iso()
        with self._connect(isolation_level=None) as conn:
            conn.execute("BEGIN IMMEDIATE")
            latest = conn.execute(
                """
                SELECT * FROM narrations
                WHERE scope = ? AND target_id = ? AND input_hash = ?
                ORDER BY created_at DESC, rowid DESC
                LIMIT 1
                """,
                (scope, target_id, input_hash),
            ).fetchone()

            if latest is not None:
                status = str(latest["status"])
                if status in ("queued", "running"):
                    conn.execute("COMMIT")
                    return self._row_to_record(latest), False
                if status == "ready" and not force:
                    conn.execute("COMMIT")
                    return self._row_to_record(latest), False

            narration_id = f"nar_{uuid4().hex[:12]}"
            result_meta = {
                "base_url": base_url,
                "request_options": request_options or {},
                "structured_output": None,
                "rendered_markdown": deterministic_markdown,
                "deterministic_markdown": deterministic_markdown,
                "grounding": None,
                "latency_ms": None,
                "error_code": None,
                "error_message": None,
                "attempt_count": 0,
            }
            conn.execute(
                """
                INSERT INTO narrations (
                    narration_id, scope, target_id, comparability_key, input_hash,
                    prompt_version, validator_version, model_id, status,
                    payload_json, result_json, created_at, updated_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                """,
                (
                    narration_id,
                    scope,
                    target_id,
                    comparability_key,
                    input_hash,
                    prompt_version,
                    validator_version,
                    model_id,
                    "queued",
                    payload_json,
                    json.dumps(result_meta),
                    now,
                    now,
                ),
            )
            created_row = conn.execute(
                "SELECT * FROM narrations WHERE narration_id = ?", (narration_id,)
            ).fetchone()
            conn.execute("COMMIT")
            assert created_row is not None
            return self._row_to_record(created_row), True

    def claim_next_queued(self) -> NarrationRecord | None:
        """Atomically claim oldest queued job as running inside BEGIN IMMEDIATE."""
        now = _utc_now_iso()
        with self._connect(isolation_level=None) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """
                SELECT * FROM narrations
                WHERE status = 'queued'
                ORDER BY created_at ASC, rowid ASC
                LIMIT 1
                """
            ).fetchone()
            if row is None:
                conn.execute("COMMIT")
                return None
            conn.execute(
                "UPDATE narrations SET status = 'running', updated_at = ? WHERE narration_id = ?",
                (now, row["narration_id"]),
            )
            updated = conn.execute(
                "SELECT * FROM narrations WHERE narration_id = ?", (row["narration_id"],)
            ).fetchone()
            conn.execute("COMMIT")
            assert updated is not None
            return self._row_to_record(updated)

    def get_job_inputs(self, narration_id: str) -> tuple[str, dict[str, Any]] | None:
        """Return (payload_json, request_options) for worker execution."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json, result_json FROM narrations WHERE narration_id = ?",
                (narration_id,),
            ).fetchone()
        if row is None:
            return None
        res = json.loads(row["result_json"])
        opts = res.get("request_options")
        return str(row["payload_json"]), dict(opts) if isinstance(opts, dict) else {}

    def complete_narration(
        self,
        narration_id: str,
        *,
        status: NarrationStatus,
        rendered_markdown: str,
        deterministic_markdown: str,
        structured_output: dict[str, Any] | None = None,
        grounding: GroundingReport | None = None,
        latency_ms: float | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        attempt_count: int = 1,
    ) -> NarrationRecord:
        """Persist terminal status and rendered artifact for a narration job."""
        now = _utc_now_iso()
        with self._connect(isolation_level=None) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM narrations WHERE narration_id = ?", (narration_id,)
            ).fetchone()
            if row is None:
                conn.execute("ROLLBACK")
                raise KeyError(f"Narration '{narration_id}' not found")
            prev_res: dict[str, Any] = json.loads(row["result_json"])
            next_res = {
                "base_url": prev_res.get("base_url", ""),
                "structured_output": structured_output,
                "rendered_markdown": rendered_markdown,
                "deterministic_markdown": deterministic_markdown,
                "grounding": grounding.model_dump(mode="json") if grounding is not None else None,
                "latency_ms": round(float(latency_ms), 2) if latency_ms is not None else None,
                "error_code": error_code,
                "error_message": error_message,
                "attempt_count": int(attempt_count),
            }
            conn.execute(
                """
                UPDATE narrations
                SET status = ?, result_json = ?, updated_at = ?, completed_at = ?
                WHERE narration_id = ?
                """,
                (status, json.dumps(next_res), now, now, narration_id),
            )
            updated = conn.execute(
                "SELECT * FROM narrations WHERE narration_id = ?", (narration_id,)
            ).fetchone()
            conn.execute("COMMIT")
            assert updated is not None
            return self._row_to_record(updated)

    def recover_orphaned_jobs(self) -> int:
        """Mark stale running rows from unclean exits as failed (WORKER_INTERRUPTED)."""
        now = _utc_now_iso()
        with self._connect(isolation_level=None) as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT * FROM narrations WHERE status = 'running'"
            ).fetchall()
            count = 0
            for row in rows:
                res: dict[str, Any] = json.loads(row["result_json"])
                res["error_code"] = "WORKER_INTERRUPTED"
                res["error_message"] = "Worker exited before narration completed."
                conn.execute(
                    """
                    UPDATE narrations
                    SET status = 'failed', result_json = ?, updated_at = ?, completed_at = ?
                    WHERE narration_id = ?
                    """,
                    (json.dumps(res), now, now, row["narration_id"]),
                )
                count += 1
            conn.execute("COMMIT")
            return count

    def get_narration(self, narration_id: str) -> NarrationRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM narrations WHERE narration_id = ?", (narration_id,)
            ).fetchone()
        return self._row_to_record(row) if row is not None else None

    def list_for_target(
        self, scope: NarrationScope, target_id: str, *, limit: int = 20
    ) -> list[NarrationRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM narrations
                WHERE scope = ? AND target_id = ?
                ORDER BY created_at DESC, rowid DESC
                LIMIT ?
                """,
                (scope, target_id, int(limit)),
            ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def list_recent(self, *, limit: int = 20) -> list[NarrationRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM narrations
                ORDER BY created_at DESC, rowid DESC
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def count_active(self) -> tuple[int, int]:
        """Return (queued_count, running_count)."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM narrations "
                "WHERE status IN ('queued', 'running') GROUP BY status"
            ).fetchall()
        counts = {str(r["status"]): int(r["cnt"]) for r in rows}
        return counts.get("queued", 0), counts.get("running", 0)
