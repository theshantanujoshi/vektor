"""Dedicated SQLite state store (~/.vektor/watcher.db) & WAL configuration helper."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from collections.abc import Iterable, Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

WatchRole = Literal["auto", "player", "reference"]
ReceiptStatus = Literal["pending_settle", "ingested", "duplicate", "failed", "ignored"]
AnalysisStatus = Literal["not_requested", "analyzed", "skipped_no_refs", "failed"]


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp string."""
    return datetime.now(UTC).isoformat()


def normalize_path(path: Path | str) -> Path:
    """Resolve user path consistently into an absolute filesystem Path."""
    return Path(path).expanduser().resolve()


def normalize_path_str(path: Path | str) -> str:
    """Return canonical string key for a filesystem path."""
    return str(normalize_path(path))


def source_id_for_path(root_path: Path | str) -> str:
    """Compute stable deterministic watch source identifier from normalized root path."""
    norm = normalize_path_str(root_path).lower()
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]
    return f"src_{digest}"


def default_openplanet_runs_dir() -> Path:
    """Resolve the shared DataSender capture / watcher root, with an optional override."""
    override = os.environ.get("VEKTOR_CAPTURE_DIR", "").strip()
    if override:
        return normalize_path(override)
    return Path.home() / "OpenplanetNext" / "PluginStorage" / "vektor" / "runs"


def configure_wal_sqlite(db_path: Path, *, busy_timeout_ms: int = 15000) -> str:
    """Enable SQLite WAL + busy_timeout cleanly without mutating M1 schema or store.py."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    last_exc: Exception | None = None
    for attempt in range(5):
        try:
            with closing(
                sqlite3.connect(db_path, timeout=busy_timeout_ms / 1000.0)
            ) as conn:
                conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
                mode_row = conn.execute("PRAGMA journal_mode = WAL").fetchone()
                conn.execute("PRAGMA synchronous = NORMAL")
                return str(mode_row[0]).lower() if mode_row else "wal"
        except sqlite3.OperationalError as exc:
            last_exc = exc
            time.sleep(0.05 * (2**attempt))
    if last_exc is not None:
        raise last_exc
    return "wal"


@dataclass(frozen=True)
class WatchedSourceRecord:
    """Registered telemetry directory watched by M2-B."""

    source_id: str
    root_path: str
    label: str
    role: WatchRole
    recursive: bool
    enabled: bool
    auto_analyze: bool
    scan_existing: bool
    is_default_openplanet: bool
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class IngestReceiptRecord:
    """Deterministic operational ledger row for one discovered file path."""

    source_path: str
    source_id: str
    status: ReceiptStatus
    file_size: int | None
    mtime_ns: int | None
    content_sha256: str | None
    run_id: str | None
    duplicate_of_path: str | None
    is_reference: bool | None
    analysis_status: AnalysisStatus
    attempt_count: int
    next_retry_at: float
    last_error: str | None
    source_missing: bool
    first_seen_at: str
    updated_at: str


class PriorWatcherReceiptState(BaseModel):
    """The mutable columns captured before a receipt is marked for deletion."""

    model_config = ConfigDict(frozen=True, from_attributes=True)

    source_path: str
    source_id: str
    status: ReceiptStatus
    file_size: int | None = None
    mtime_ns: int | None = None
    content_sha256: str | None = None
    run_id: str | None = None
    duplicate_of_path: str | None = None
    is_reference: bool | None = None
    analysis_status: AnalysisStatus
    attempt_count: int = 0
    next_retry_at: float = 0.0
    last_error: str | None = None
    source_missing: bool = False
    updated_at: str | None = None

    @classmethod
    def from_receipt(cls, receipt: IngestReceiptRecord) -> PriorWatcherReceiptState:
        return cls.model_validate(receipt)

    def matches(self, receipt: IngestReceiptRecord | None) -> bool:
        if receipt is None:
            return False
        actual = self.from_receipt(receipt)
        if self.updated_at is None:
            # Legacy snapshots captured the other mutable fields without a timestamp.
            actual = actual.model_copy(update={"updated_at": None})
        return self == actual


class Stage1ReceiptMarker(BaseModel):
    """The observed state of an ignored receipt and its committed batch revision."""

    model_config = ConfigDict(frozen=True)

    source_path: str
    status: Literal["ignored"] = "ignored"
    last_error: Literal["deleted_by_operator"] = "deleted_by_operator"
    updated_at: str
    stage1_watcher_revision: int | None
    file_size: int | None = None
    mtime_ns: int | None = None
    content_sha256: str | None = None
    run_id: str | None = None
    source_missing: bool = False

    @classmethod
    def from_receipt(
        cls, receipt: IngestReceiptRecord, *, stage1_watcher_revision: int | None
    ) -> Stage1ReceiptMarker:
        if receipt.status != "ignored" or receipt.last_error != "deleted_by_operator":
            raise ValueError("Stage 1 markers require an operator-deleted receipt")
        return cls(
            source_path=receipt.source_path,
            updated_at=receipt.updated_at,
            stage1_watcher_revision=stage1_watcher_revision,
            file_size=receipt.file_size,
            mtime_ns=receipt.mtime_ns,
            content_sha256=receipt.content_sha256,
            run_id=receipt.run_id,
            source_missing=receipt.source_missing,
        )


@dataclass(frozen=True)
class WatcherReceiptConflict:
    """Evidence read inside a rejected batch transaction."""

    source_path: str
    actual: IngestReceiptRecord | None
    detail: str
    expected_stage1_revision: int | None = None
    actual_watcher_revision: int | None = None
    expected_stage1_updated_at: str | None = None


@dataclass(frozen=True)
class Stage1WatcherResult:
    committed: bool
    revision: int
    markers: tuple[Stage1ReceiptMarker, ...] = ()
    conflicts: tuple[WatcherReceiptConflict, ...] = ()


@dataclass(frozen=True)
class WatcherBatchRestoreResult:
    committed: bool
    revision: int
    restored_paths: tuple[str, ...] = ()
    conflicts: tuple[WatcherReceiptConflict, ...] = ()


@dataclass(frozen=True)
class WatcherRuntimeState:
    """Persistent watcher ownership & activity snapshot shared across processes."""

    owner_mode: Literal["embedded", "external", "disabled"]
    owner_pid: int | None
    state: Literal["running", "paused", "observer", "disabled", "error"]
    last_scan_at: str | None
    last_error: str | None
    revision: int


class WatcherStore:
    """SQLite operational state store (`~/.vektor/watcher.db`), separate from M1 `vektor.db`."""

    def __init__(self, base_dir: Path, *, busy_timeout_ms: int = 15000) -> None:
        self.base_dir = Path(base_dir)
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.base_dir / "watcher.db"
        self.busy_timeout_ms = int(busy_timeout_ms)
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(
            sqlite3.connect(self.db_path, timeout=self.busy_timeout_ms / 1000.0)
        ) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute(f"PRAGMA busy_timeout = {self.busy_timeout_ms}")
            with conn:
                yield conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS watch_sources (
                    source_id TEXT PRIMARY KEY,
                    root_path TEXT UNIQUE NOT NULL,
                    label TEXT NOT NULL,
                    role TEXT NOT NULL,
                    recursive INTEGER NOT NULL DEFAULT 1,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    auto_analyze INTEGER NOT NULL DEFAULT 0,
                    scan_existing INTEGER NOT NULL DEFAULT 1,
                    is_default_openplanet INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ingest_receipts (
                    source_path TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    file_size INTEGER,
                    mtime_ns INTEGER,
                    content_sha256 TEXT,
                    run_id TEXT,
                    duplicate_of_path TEXT,
                    is_reference INTEGER,
                    analysis_status TEXT NOT NULL DEFAULT 'not_requested',
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    next_retry_at REAL NOT NULL DEFAULT 0.0,
                    last_error TEXT,
                    source_missing INTEGER NOT NULL DEFAULT 0,
                    first_seen_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_receipts_sha_status
                    ON ingest_receipts(content_sha256, status);
                CREATE INDEX IF NOT EXISTS idx_receipts_run_id
                    ON ingest_receipts(run_id, status);
                CREATE INDEX IF NOT EXISTS idx_receipts_updated
                    ON ingest_receipts(updated_at DESC);

                CREATE TABLE IF NOT EXISTS watcher_meta (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            now = utc_now_iso()
            conn.execute(
                "INSERT OR IGNORE INTO watcher_meta (key, value_json, updated_at) VALUES (?, ?, ?)",
                ("revision", "0", now),
            )
            conn.execute(
                "INSERT OR IGNORE INTO watcher_meta (key, value_json, updated_at) VALUES (?, ?, ?)",
                ("openplanet_discovery_suppressed", "false", now),
            )
            conn.execute(
                "INSERT OR IGNORE INTO watcher_meta (key, value_json, updated_at) VALUES (?, ?, ?)",
                (
                    "runtime",
                    json.dumps(
                        {
                            "owner_mode": "disabled",
                            "owner_pid": None,
                            "state": "disabled",
                            "last_scan_at": None,
                            "last_error": None,
                        }
                    ),
                    now,
                ),
            )

    @staticmethod
    def _read_revision(conn: sqlite3.Connection) -> int:
        row = conn.execute(
            "SELECT value_json FROM watcher_meta WHERE key = 'revision'"
        ).fetchone()
        return int(json.loads(row["value_json"])) if row is not None else 0

    @staticmethod
    def _bump_revision(conn: sqlite3.Connection) -> int:
        nxt = WatcherStore._read_revision(conn) + 1
        conn.execute(
            """
            INSERT INTO watcher_meta (key, value_json, updated_at)
            VALUES ('revision', ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value_json = excluded.value_json,
                updated_at = excluded.updated_at
            """,
            (json.dumps(nxt), utc_now_iso()),
        )
        return nxt

    @staticmethod
    def _row_to_source(row: sqlite3.Row) -> WatchedSourceRecord:
        return WatchedSourceRecord(
            source_id=str(row["source_id"]),
            root_path=str(row["root_path"]),
            label=str(row["label"]),
            role=row["role"],  # type: ignore[arg-type]
            recursive=bool(row["recursive"]),
            enabled=bool(row["enabled"]),
            auto_analyze=bool(row["auto_analyze"]),
            scan_existing=bool(row["scan_existing"]),
            is_default_openplanet=bool(row["is_default_openplanet"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    @staticmethod
    def _row_to_receipt(row: sqlite3.Row) -> IngestReceiptRecord:
        raw_is_ref = row["is_reference"]
        return IngestReceiptRecord(
            source_path=str(row["source_path"]),
            source_id=str(row["source_id"]),
            status=row["status"],  # type: ignore[arg-type]
            file_size=int(row["file_size"]) if row["file_size"] is not None else None,
            mtime_ns=int(row["mtime_ns"]) if row["mtime_ns"] is not None else None,
            content_sha256=(
                str(row["content_sha256"]) if row["content_sha256"] is not None else None
            ),
            run_id=str(row["run_id"]) if row["run_id"] is not None else None,
            duplicate_of_path=(
                str(row["duplicate_of_path"]) if row["duplicate_of_path"] is not None else None
            ),
            is_reference=(bool(raw_is_ref) if raw_is_ref is not None else None),
            analysis_status=row["analysis_status"],  # type: ignore[arg-type]
            attempt_count=int(row["attempt_count"]),
            next_retry_at=float(row["next_retry_at"]),
            last_error=str(row["last_error"]) if row["last_error"] is not None else None,
            source_missing=bool(row["source_missing"]),
            first_seen_at=str(row["first_seen_at"]),
            updated_at=str(row["updated_at"]),
        )

    # ------------------------------------------------------------------
    # Watched Sources
    # ------------------------------------------------------------------
    def list_sources(self, *, enabled_only: bool = False) -> list[WatchedSourceRecord]:
        sql = "SELECT * FROM watch_sources"
        if enabled_only:
            sql += " WHERE enabled = 1"
        sql += " ORDER BY is_default_openplanet DESC, created_at ASC"
        with self._connect() as conn:
            rows = conn.execute(sql).fetchall()
        return [self._row_to_source(r) for r in rows]

    def get_source(self, source_id: str) -> WatchedSourceRecord:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM watch_sources WHERE source_id = ?", (source_id,)
            ).fetchone()
        if row is None:
            raise KeyError(f"Watch source '{source_id}' not found")
        return self._row_to_source(row)

    def upsert_source(
        self,
        root_path: Path | str,
        *,
        label: str | None = None,
        role: WatchRole = "auto",
        recursive: bool = True,
        enabled: bool = True,
        auto_analyze: bool = False,
        scan_existing: bool = True,
        is_default_openplanet: bool = False,
    ) -> WatchedSourceRecord:
        norm = normalize_path(root_path)
        norm_str = str(norm)
        sid = source_id_for_path(norm)
        resolved_label = (label or norm.name or norm_str).strip() or norm_str
        now = utc_now_iso()

        with self._connect() as conn:
            existing = conn.execute(
                "SELECT created_at FROM watch_sources WHERE source_id = ?", (sid,)
            ).fetchone()
            created_at = str(existing["created_at"]) if existing is not None else now
            conn.execute(
                """
                INSERT INTO watch_sources (
                    source_id, root_path, label, role, recursive, enabled,
                    auto_analyze, scan_existing, is_default_openplanet,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_id) DO UPDATE SET
                    root_path = excluded.root_path,
                    label = excluded.label,
                    role = excluded.role,
                    recursive = excluded.recursive,
                    enabled = excluded.enabled,
                    auto_analyze = excluded.auto_analyze,
                    scan_existing = excluded.scan_existing,
                    is_default_openplanet = excluded.is_default_openplanet,
                    updated_at = excluded.updated_at
                """,
                (
                    sid,
                    norm_str,
                    resolved_label,
                    role,
                    1 if recursive else 0,
                    1 if enabled else 0,
                    1 if auto_analyze else 0,
                    1 if scan_existing else 0,
                    1 if is_default_openplanet else 0,
                    created_at,
                    now,
                ),
            )
            if is_default_openplanet:
                conn.execute(
                    """
                    INSERT INTO watcher_meta (key, value_json, updated_at)
                    VALUES ('openplanet_discovery_suppressed', 'false', ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value_json = 'false',
                        updated_at = excluded.updated_at
                    """,
                    (now,),
                )
            self._bump_revision(conn)
            row = conn.execute(
                "SELECT * FROM watch_sources WHERE source_id = ?", (sid,)
            ).fetchone()
        assert row is not None
        return self._row_to_source(row)

    def update_source(
        self,
        source_id: str,
        *,
        label: str | None = None,
        role: WatchRole | None = None,
        recursive: bool | None = None,
        enabled: bool | None = None,
        auto_analyze: bool | None = None,
        scan_existing: bool | None = None,
    ) -> WatchedSourceRecord:
        existing = self.get_source(source_id)
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE watch_sources SET
                    label = ?,
                    role = ?,
                    recursive = ?,
                    enabled = ?,
                    auto_analyze = ?,
                    scan_existing = ?,
                    updated_at = ?
                WHERE source_id = ?
                """,
                (
                    label.strip() if label is not None else existing.label,
                    role if role is not None else existing.role,
                    1 if (existing.recursive if recursive is None else recursive) else 0,
                    1 if (existing.enabled if enabled is None else enabled) else 0,
                    1
                    if (existing.auto_analyze if auto_analyze is None else auto_analyze)
                    else 0,
                    1
                    if (existing.scan_existing if scan_existing is None else scan_existing)
                    else 0,
                    utc_now_iso(),
                    source_id,
                ),
            )
            self._bump_revision(conn)
            row = conn.execute(
                "SELECT * FROM watch_sources WHERE source_id = ?", (source_id,)
            ).fetchone()
        assert row is not None
        return self._row_to_source(row)

    def delete_source(self, source_id: str) -> None:
        existing = self.get_source(source_id)
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute("DELETE FROM watch_sources WHERE source_id = ?", (source_id,))
            if existing.is_default_openplanet:
                conn.execute(
                    """
                    INSERT INTO watcher_meta (key, value_json, updated_at)
                    VALUES ('openplanet_discovery_suppressed', 'true', ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value_json = 'true',
                        updated_at = excluded.updated_at
                    """,
                    (now,),
                )
            self._bump_revision(conn)

    def ensure_openplanet_default_source(
        self, candidate_dir: Path | None = None
    ) -> WatchedSourceRecord | None:
        """Auto-register existing Openplanet capture dir unless explicitly dismissed by user."""
        target = normalize_path(candidate_dir or default_openplanet_runs_dir())
        if not target.is_dir():
            return None
        with self._connect() as conn:
            sup_row = conn.execute(
                "SELECT value_json FROM watcher_meta WHERE key = 'openplanet_discovery_suppressed'"
            ).fetchone()
            suppressed = bool(json.loads(sup_row["value_json"])) if sup_row is not None else False
            if suppressed:
                return None
            existing = conn.execute(
                "SELECT * FROM watch_sources WHERE source_id = ?",
                (source_id_for_path(target),),
            ).fetchone()
            if existing is not None:
                return self._row_to_source(existing)

        return self.upsert_source(
            target,
            label="Openplanet Captures",
            role="auto",
            recursive=True,
            enabled=True,
            auto_analyze=False,
            scan_existing=True,
            is_default_openplanet=True,
        )

    # ------------------------------------------------------------------
    # Ingestion Receipts
    # ------------------------------------------------------------------
    def _read_receipt(
        self, conn: sqlite3.Connection, source_path: str
    ) -> IngestReceiptRecord | None:
        row = conn.execute(
            "SELECT * FROM ingest_receipts WHERE source_path = ?", (source_path,)
        ).fetchone()
        return self._row_to_receipt(row) if row is not None else None

    def get_receipt(self, source_path: Path | str) -> IngestReceiptRecord | None:
        key = normalize_path_str(source_path)
        with self._connect() as conn:
            return self._read_receipt(conn, key)

    def find_ingested_by_sha256(
        self, content_sha256: str, *, exclude_path: str | None = None
    ) -> IngestReceiptRecord | None:
        with self._connect() as conn:
            if exclude_path is not None:
                row = conn.execute(
                    """
                    SELECT * FROM ingest_receipts
                    WHERE content_sha256 = ? AND status = 'ingested' AND source_path != ?
                    ORDER BY first_seen_at ASC LIMIT 1
                    """,
                    (content_sha256, exclude_path),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT * FROM ingest_receipts
                    WHERE content_sha256 = ? AND status = 'ingested'
                    ORDER BY first_seen_at ASC LIMIT 1
                    """,
                    (content_sha256,),
                ).fetchone()
        return self._row_to_receipt(row) if row is not None else None

    def find_ingested_by_run_id(self, run_id: str) -> list[IngestReceiptRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM ingest_receipts WHERE run_id = ? AND status = 'ingested'",
                (run_id,),
            ).fetchall()
        return [self._row_to_receipt(r) for r in rows]

    def upsert_receipt(
        self,
        source_path: Path | str,
        *,
        source_id: str,
        status: ReceiptStatus,
        file_size: int | None = None,
        mtime_ns: int | None = None,
        content_sha256: str | None = None,
        run_id: str | None = None,
        duplicate_of_path: str | None = None,
        is_reference: bool | None = None,
        analysis_status: AnalysisStatus = "not_requested",
        attempt_count: int = 0,
        next_retry_at: float = 0.0,
        last_error: str | None = None,
        source_missing: bool = False,
    ) -> IngestReceiptRecord:
        key = normalize_path_str(source_path)
        now = utc_now_iso()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT first_seen_at FROM ingest_receipts WHERE source_path = ?", (key,)
            ).fetchone()
            first_seen = str(existing["first_seen_at"]) if existing is not None else now
            conn.execute(
                """
                INSERT INTO ingest_receipts (
                    source_path, source_id, status, file_size, mtime_ns,
                    content_sha256, run_id, duplicate_of_path, is_reference,
                    analysis_status, attempt_count, next_retry_at, last_error,
                    source_missing, first_seen_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_path) DO UPDATE SET
                    source_id = excluded.source_id,
                    status = excluded.status,
                    file_size = excluded.file_size,
                    mtime_ns = excluded.mtime_ns,
                    content_sha256 = excluded.content_sha256,
                    run_id = excluded.run_id,
                    duplicate_of_path = excluded.duplicate_of_path,
                    is_reference = excluded.is_reference,
                    analysis_status = excluded.analysis_status,
                    attempt_count = excluded.attempt_count,
                    next_retry_at = excluded.next_retry_at,
                    last_error = excluded.last_error,
                    source_missing = excluded.source_missing,
                    updated_at = excluded.updated_at
                """,
                (
                    key,
                    source_id,
                    status,
                    file_size,
                    mtime_ns,
                    content_sha256,
                    run_id,
                    duplicate_of_path,
                    (1 if is_reference else 0) if is_reference is not None else None,
                    analysis_status,
                    attempt_count,
                    next_retry_at,
                    last_error,
                    1 if source_missing else 0,
                    first_seen,
                    now,
                ),
            )
            self._bump_revision(conn)
            row = conn.execute(
                "SELECT * FROM ingest_receipts WHERE source_path = ?", (key,)
            ).fetchone()
        assert row is not None
        return self._row_to_receipt(row)

    def mark_source_missing(self, source_path: str, *, missing: bool = True) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE ingest_receipts
                SET source_missing = ?, updated_at = ?
                WHERE source_path = ? AND source_missing != ?
                """,
                (1 if missing else 0, utc_now_iso(), source_path, 1 if missing else 0),
            )
            if conn.total_changes > 0:
                self._bump_revision(conn)

    def list_receipts(
        self,
        *,
        limit: int = 50,
        status: ReceiptStatus | None = None,
        source_id: str | None = None,
    ) -> list[IngestReceiptRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        if source_id is not None:
            clauses.append("source_id = ?")
            params.append(source_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM ingest_receipts {where} ORDER BY updated_at DESC LIMIT ?"
        params.append(max(1, limit))
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_receipt(r) for r in rows]

    def list_all_receipts(self) -> list[IngestReceiptRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM ingest_receipts ORDER BY updated_at DESC"
            ).fetchall()
        return [self._row_to_receipt(r) for r in rows]

    def count_receipts_by_status(self) -> dict[str, int]:
        counts = {
            "pending_settle": 0,
            "ingested": 0,
            "duplicate": 0,
            "failed": 0,
            "ignored": 0,
        }
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM ingest_receipts GROUP BY status"
            ).fetchall()
        for r in rows:
            counts[str(r["status"])] = int(r["cnt"])
        return counts

    def mark_receipt_ignored_by_run_id(
        self, run_id: str, *, last_error: str = "deleted_by_operator"
    ) -> list[str]:
        """Mark all watcher receipts belonging to run_id as ignored due to deletion."""
        now = utc_now_iso()
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT source_path FROM ingest_receipts WHERE run_id = ?",
                (run_id,),
            ).fetchall()
            paths = [str(r["source_path"]) for r in rows]
            if paths:
                conn.execute(
                    """
                    UPDATE ingest_receipts
                    SET status = 'ignored', last_error = ?, updated_at = ?
                    WHERE run_id = ?
                    """,
                    (last_error, now, run_id),
                )
                if conn.total_changes > 0:
                    self._bump_revision(conn)
        return paths

    def restore_deleted_receipts_by_run_id(self, run_id: str) -> list[str]:
        """Restore operator-deleted ignored receipts back to ingested during cancel rollback."""
        now = utc_now_iso()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT source_path FROM ingest_receipts
                WHERE run_id = ?
                  AND status = 'ignored'
                  AND COALESCE(last_error, '') = 'deleted_by_operator'
                """,
                (run_id,),
            ).fetchall()
            paths = [str(r["source_path"]) for r in rows]
            if paths:
                conn.execute(
                    """
                    UPDATE ingest_receipts
                    SET status = 'ingested', last_error = NULL, updated_at = ?
                    WHERE run_id = ?
                      AND status = 'ignored'
                      AND COALESCE(last_error, '') = 'deleted_by_operator'
                    """,
                    (now, run_id),
                )
                if conn.total_changes > 0:
                    self._bump_revision(conn)
        return paths

    @contextmanager
    def _receipt_batch_transaction(self) -> Iterator[sqlite3.Connection]:
        with closing(
            sqlite3.connect(
                self.db_path, timeout=self.busy_timeout_ms / 1000.0, isolation_level=None
            )
        ) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute(f"PRAGMA busy_timeout = {self.busy_timeout_ms}")
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            finally:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")

    def mark_receipts_ignored_snapshot(
        self, expected_priors: Sequence[PriorWatcherReceiptState]
    ) -> Stage1WatcherResult:
        """Mark the captured receipts only if the full batch still matches Stage 0."""
        priors = tuple(expected_priors)
        if not priors:
            return Stage1WatcherResult(committed=True, revision=self.get_revision())

        with self._receipt_batch_transaction() as conn:
            revision = self._read_revision(conn)
            conflicts: list[WatcherReceiptConflict] = []
            matched: list[IngestReceiptRecord] = []
            seen: set[str] = set()
            for prior in priors:
                actual = self._read_receipt(conn, prior.source_path)
                if prior.source_path in seen:
                    detail = "Duplicate receipt path in Stage 1 batch"
                elif actual is None:
                    detail = "Receipt is missing"
                elif not prior.matches(actual):
                    detail = "Receipt differs from the Stage 0 snapshot"
                else:
                    matched.append(actual)
                    seen.add(prior.source_path)
                    continue
                conflicts.append(
                    WatcherReceiptConflict(
                        source_path=prior.source_path,
                        actual=actual,
                        detail=detail,
                        actual_watcher_revision=revision,
                    )
                )
            if conflicts:
                return Stage1WatcherResult(
                    committed=False, revision=revision, conflicts=tuple(conflicts)
                )

            now = utc_now_iso()
            conn.executemany(
                """
                UPDATE ingest_receipts
                SET status = 'ignored', last_error = 'deleted_by_operator', updated_at = ?
                WHERE source_path = ?
                """,
                ((now, receipt.source_path) for receipt in matched),
            )
            revision = self._bump_revision(conn)
            markers = tuple(
                Stage1ReceiptMarker.from_receipt(
                    replace(
                        receipt, status="ignored", last_error="deleted_by_operator", updated_at=now
                    ),
                    stage1_watcher_revision=revision,
                )
                for receipt in matched
            )
            conn.execute("COMMIT")
        return Stage1WatcherResult(committed=True, revision=revision, markers=markers)

    def restore_receipts_batch_if_unchanged(
        self, items: Sequence[tuple[PriorWatcherReceiptState, Stage1ReceiptMarker]]
    ) -> WatcherBatchRestoreResult:
        """Restore the captured columns if every receipt and the batch revision still match."""
        batch = tuple(items)
        if not batch:
            return WatcherBatchRestoreResult(committed=True, revision=self.get_revision())

        with self._receipt_batch_transaction() as conn:
            revision = self._read_revision(conn)
            conflicts: list[WatcherReceiptConflict] = []
            seen: set[str] = set()
            for prior, marker in batch:
                actual = self._read_receipt(conn, prior.source_path)
                expected = prior.model_copy(
                    update={
                        "status": marker.status,
                        "last_error": marker.last_error,
                        "updated_at": marker.updated_at,
                    }
                )
                if prior.source_path in seen:
                    detail = "Duplicate receipt path in restoration batch"
                elif prior.source_path != marker.source_path:
                    detail = "Receipt path differs from the Stage 1 marker"
                elif marker.stage1_watcher_revision is None:
                    detail = "Stage 1 marker has no proven watcher revision"
                elif marker.stage1_watcher_revision != revision:
                    detail = "Watcher revision changed since Stage 1"
                elif actual is None:
                    detail = "Receipt is missing"
                elif not expected.matches(actual) or marker != Stage1ReceiptMarker.from_receipt(
                    actual, stage1_watcher_revision=revision
                ):
                    detail = "Receipt differs from the Stage 1 state"
                else:
                    seen.add(prior.source_path)
                    continue
                conflicts.append(
                    WatcherReceiptConflict(
                        source_path=prior.source_path,
                        actual=actual,
                        detail=detail,
                        expected_stage1_revision=marker.stage1_watcher_revision,
                        actual_watcher_revision=revision,
                        expected_stage1_updated_at=marker.updated_at,
                    )
                )
            if conflicts:
                return WatcherBatchRestoreResult(
                    committed=False, revision=revision, conflicts=tuple(conflicts)
                )

            now = utc_now_iso()
            conn.executemany(
                """
                UPDATE ingest_receipts SET source_id = ?, status = ?, file_size = ?,
                    mtime_ns = ?, content_sha256 = ?, run_id = ?, duplicate_of_path = ?,
                    is_reference = ?, analysis_status = ?, attempt_count = ?, next_retry_at = ?,
                    last_error = ?, source_missing = ?, updated_at = ?
                WHERE source_path = ?
                """,
                (
                    (
                        prior.source_id,
                        prior.status,
                        prior.file_size,
                        prior.mtime_ns,
                        prior.content_sha256,
                        prior.run_id,
                        prior.duplicate_of_path,
                        prior.is_reference,
                        prior.analysis_status,
                        prior.attempt_count,
                        prior.next_retry_at,
                        prior.last_error,
                        prior.source_missing,
                        now,
                        prior.source_path,
                    )
                    for prior, _ in batch
                ),
            )
            revision = self._bump_revision(conn)
            conn.execute("COMMIT")
        return WatcherBatchRestoreResult(
            committed=True,
            revision=revision,
            restored_paths=tuple(prior.source_path for prior, _ in batch),
        )

    def reset_deleted_receipts_by_run_ids(self, run_ids: Iterable[str]) -> list[str]:
        """Requeue present deleted receipts back to pending_settle when explicitly requested."""
        clean_ids = [str(rid) for rid in dict.fromkeys(run_ids) if rid]
        if not clean_ids:
            return []
        now = utc_now_iso()
        placeholders = ",".join("?" for _ in clean_ids)
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT source_path FROM ingest_receipts
                WHERE run_id IN ({placeholders})
                  AND status = 'ignored'
                  AND COALESCE(last_error, '') = 'deleted_by_operator'
                  AND source_missing = 0
                """,
                clean_ids,
            ).fetchall()
            paths = [str(r["source_path"]) for r in rows]
            if paths:
                path_holders = ",".join("?" for _ in paths)
                conn.execute(
                    f"""
                    UPDATE ingest_receipts SET
                        status = 'pending_settle',
                        file_size = NULL,
                        mtime_ns = NULL,
                        attempt_count = 0,
                        next_retry_at = 0.0,
                        last_error = NULL,
                        updated_at = ?
                    WHERE source_path IN ({path_holders})
                    """,
                    [now, *paths],
                )
                self._bump_revision(conn)
        return paths

    def reset_receipts_for_retry(self, source_paths: list[str] | None = None) -> list[str]:
        now = utc_now_iso()
        with self._connect() as conn:
            if source_paths is not None:
                if not source_paths:
                    return []
                norm_keys = [normalize_path_str(p) for p in source_paths]
                placeholders = ",".join("?" for _ in norm_keys)
                sql = (
                    "SELECT source_path FROM ingest_receipts "
                    f"WHERE source_path IN ({placeholders}) "
                    "AND NOT ("
                    "    status = 'ignored' AND COALESCE(last_error, '') = 'deleted_by_operator'"
                    ")"
                )
                rows = conn.execute(sql, norm_keys).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT source_path FROM ingest_receipts
                    WHERE status IN ('failed', 'ignored')
                      AND NOT (
                          status = 'ignored' AND COALESCE(last_error, '') = 'deleted_by_operator'
                      )
                    """
                ).fetchall()
            targets = [str(r["source_path"]) for r in rows]
            if targets:
                placeholders = ",".join("?" for _ in targets)
                conn.execute(
                    f"""
                    UPDATE ingest_receipts SET
                        status = 'pending_settle',
                        file_size = NULL,
                        mtime_ns = NULL,
                        attempt_count = 0,
                        next_retry_at = 0.0,
                        last_error = NULL,
                        updated_at = ?
                    WHERE source_path IN ({placeholders})
                    """,
                    [now, *targets],
                )
                self._bump_revision(conn)
        return targets

    # ------------------------------------------------------------------
    # Runtime State & Revision Tracking
    # ------------------------------------------------------------------
    def requeue_deleted_receipts_at_paths(
        self, run_id: str, source_paths: Iterable[str]
    ) -> tuple[str, ...]:
        """Requeue receipts for verified captures belonging to the restored run."""
        paths = tuple(dict.fromkeys(normalize_path_str(path) for path in source_paths))
        if not paths:
            return ()
        now = utc_now_iso()
        with self._receipt_batch_transaction() as conn:
            requeued: list[str] = []
            for path in paths:
                cursor = conn.execute(
                    """
                    UPDATE ingest_receipts
                    SET status = 'pending_settle', file_size = NULL, mtime_ns = NULL,
                        attempt_count = 0, next_retry_at = 0.0, last_error = NULL,
                        source_missing = 0, updated_at = ?
                    WHERE source_path = ? AND run_id = ?
                        AND status = 'ignored' AND last_error = 'deleted_by_operator'
                    """,
                    (now, path, run_id),
                )
                if cursor.rowcount:
                    requeued.append(path)
            if requeued:
                self._bump_revision(conn)
            conn.execute("COMMIT")
        return tuple(requeued)

    def get_revision(self) -> int:
        with self._connect() as conn:
            return self._read_revision(conn)

    def get_runtime_state(self) -> WatcherRuntimeState:
        with self._connect() as conn:
            rt_row = conn.execute(
                "SELECT value_json FROM watcher_meta WHERE key = 'runtime'"
            ).fetchone()
            rev_row = conn.execute(
                "SELECT value_json FROM watcher_meta WHERE key = 'revision'"
            ).fetchone()
        payload = json.loads(rt_row["value_json"]) if rt_row is not None else {}
        revision = int(json.loads(rev_row["value_json"])) if rev_row is not None else 0
        return WatcherRuntimeState(
            owner_mode=payload.get("owner_mode", "disabled"),
            owner_pid=payload.get("owner_pid"),
            state=payload.get("state", "disabled"),
            last_scan_at=payload.get("last_scan_at"),
            last_error=payload.get("last_error"),
            revision=revision,
        )

    def set_runtime_state(
        self,
        *,
        owner_mode: Literal["embedded", "external", "disabled"],
        owner_pid: int | None,
        state: Literal["running", "paused", "observer", "disabled", "error"],
        last_scan_at: str | None = None,
        last_error: str | None = None,
        bump_revision: bool = True,
    ) -> WatcherRuntimeState:
        now = utc_now_iso()
        with self._connect() as conn:
            prev_row = conn.execute(
                "SELECT value_json FROM watcher_meta WHERE key = 'runtime'"
            ).fetchone()
            prev = json.loads(prev_row["value_json"]) if prev_row is not None else {}
            payload = {
                "owner_mode": owner_mode,
                "owner_pid": owner_pid,
                "state": state,
                "last_scan_at": (
                    last_scan_at if last_scan_at is not None else prev.get("last_scan_at")
                ),
                "last_error": last_error,
            }
            conn.execute(
                """
                INSERT INTO watcher_meta (key, value_json, updated_at)
                VALUES ('runtime', ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (json.dumps(payload), now),
            )
            revision = (
                self._bump_revision(conn) if bump_revision else self.get_revision()
            )
        return WatcherRuntimeState(
            owner_mode=owner_mode,
            owner_pid=owner_pid,
            state=state,
            last_scan_at=payload["last_scan_at"],
            last_error=last_error,
            revision=revision,
        )
