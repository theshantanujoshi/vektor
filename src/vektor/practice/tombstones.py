"""Durable deletion tombstones, fail-closed practice DB gates, and OS-backed lifecycle locks."""

from __future__ import annotations

import os
import random
import sqlite3
import sys
import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Literal

from vektor.core.schema import CanonicalRun
from vektor.practice.fingerprint import (
    compute_canonical_telemetry_sha256,
    compute_file_raw_sha256,
    compute_legacy_canonical_telemetry_sha256,
)

_BUSY_TIMEOUT_MS = 15000
_READ_RETRY_ATTEMPTS = 5
_READ_RETRY_BASE_S = 0.02

_REGISTRY_GUARD = threading.Lock()
_THREAD_STATE = threading.local()


@dataclass
class _LockEntry:
    kind: Literal["lifecycle", "delete_exec"]
    rlock: threading.RLock
    depth: int = 0
    fh: IO[bytes] | None = None


_LOCK_ENTRIES: dict[tuple[str, str], _LockEntry] = {}


@dataclass(frozen=True)
class TombstoneMatch:
    """Result returned when an incoming capture matches an active tombstone."""

    tombstone_id: str
    run_id: str
    comparability_key: str
    matched_by: Literal["run_id", "telemetry_sha256", "raw_file_sha256"]
    reason: str


class TombstoneReadinessError(RuntimeError):
    """Raised when practice.db exists on disk without initialized required guard tables."""


class RunPendingDeletionError(Exception):
    """Raised when an operation targets or cites a run currently pending deletion."""

    def __init__(self, run_ids: Iterable[str], message: str | None = None) -> None:
        ordered = tuple(dict.fromkeys(run_ids))
        self.run_ids: tuple[str, ...] = ordered
        msg = message or f"Run(s) currently pending deletion: {', '.join(ordered)}"
        super().__init__(msg)


class RunLifecycleEligibilityError(Exception):
    """Raised when run, reference, candidate, or hypothesis eligibility changes before commit."""

    def __init__(
        self,
        code: str,
        run_ids: Iterable[str] = (),
        detail: str | None = None,
    ) -> None:
        self.code = str(code)
        self.run_ids: tuple[str, ...] = tuple(dict.fromkeys(run_ids))
        self.detail = detail or f"Lifecycle eligibility changed ({self.code})"
        super().__init__(self.detail)


def ensure_tombstones_schema(conn: sqlite3.Connection) -> None:
    """Create the deleted_tombstones table and active-only partial lookup indexes."""
    statements = (
        """
        CREATE TABLE IF NOT EXISTS deleted_tombstones (
            tombstone_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            comparability_key TEXT NOT NULL,
            telemetry_sha256 TEXT,
            raw_file_sha256 TEXT,
            source_paths_json TEXT NOT NULL DEFAULT '[]',
            reason TEXT NOT NULL DEFAULT 'deleted_by_operator',
            deleted_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            restored_at TEXT,
            restore_reason TEXT,
            created_at TEXT NOT NULL
        )
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_tombstones_run_id
            ON deleted_tombstones(run_id)
            WHERE status = 'active'
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_tombstones_comp_sha
            ON deleted_tombstones(comparability_key, telemetry_sha256)
            WHERE status = 'active' AND telemetry_sha256 IS NOT NULL
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_tombstones_comp_raw_sha
            ON deleted_tombstones(comparability_key, raw_file_sha256)
            WHERE status = 'active'
              AND telemetry_sha256 IS NULL
              AND raw_file_sha256 IS NOT NULL
        """,
    )
    for stmt in statements:
        conn.execute(stmt)


def ensure_lifecycle_guard_schema(conn: sqlite3.Connection) -> None:
    """Create pending_deletes and run_curations tables used by M4 pre-commit fences."""
    statements = (
        """
        CREATE TABLE IF NOT EXISTS run_curations (
            run_id TEXT PRIMARY KEY,
            curation_status TEXT NOT NULL DEFAULT 'active',
            reason TEXT,
            notes TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_run_curations_status
            ON run_curations(curation_status)
        """,
        """
        CREATE TABLE IF NOT EXISTS pending_deletes (
            run_id TEXT PRIMARY KEY,
            tombstone_id TEXT NOT NULL,
            stage TEXT NOT NULL,
            force_delete INTEGER NOT NULL DEFAULT 0,
            delete_source_file INTEGER NOT NULL DEFAULT 0,
            source_paths_json TEXT NOT NULL DEFAULT '[]',
            pre_delete_snapshot_json TEXT NOT NULL DEFAULT '{}',
            last_error TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_pending_deletes_stage
            ON pending_deletes(stage)
        """,
    )
    for stmt in statements:
        conn.execute(stmt)


def _thread_stack() -> list[tuple[str, str]]:
    stack: list[tuple[str, str]] | None = getattr(_THREAD_STATE, "lock_stack", None)
    if stack is None:
        stack = []
        _THREAD_STATE.lock_stack = stack
    return stack


def _os_lock_byte0(fh: IO[bytes]) -> None:
    fh.seek(0)
    if sys.platform == "win32":
        import msvcrt

        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
    else:  # pragma: no cover - POSIX branch
        import fcntl

        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_and_close_os_file(fh: IO[bytes]) -> None:
    try:
        fh.seek(0)
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:  # pragma: no cover - POSIX branch
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    finally:
        fh.close()


def _open_and_lock_os_file(lock_path: Path, *, deadline: float, timeout_s: float) -> IO[bytes]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0)
    fd = os.open(lock_path, flags, 0o666)
    fh = os.fdopen(fd, "r+b", buffering=0)
    try:
        fh.seek(0, os.SEEK_END)
        if fh.tell() < 1:
            fh.seek(0)
            fh.write(b"\x00")
            fh.flush()
    except BaseException:
        fh.close()
        raise

    sleep_s = 0.005
    while True:
        try:
            _os_lock_byte0(fh)
            return fh
        except OSError as exc:
            now = time.monotonic()
            if now >= deadline:
                fh.close()
                raise TimeoutError(
                    f"Timed out acquiring {lock_path.name} within {timeout_s:.2f}s"
                ) from exc
            remaining = max(0.0005, deadline - now)
            jitter = random.uniform(0.0, min(0.005, remaining))
            time.sleep(min(remaining, sleep_s + jitter))
            sleep_s = min(0.05, sleep_s * 1.5)


def _lock_key(
    base_dir: Path,
    kind: Literal["lifecycle", "delete_exec"],
    filename: str,
) -> tuple[Path, tuple[str, str]]:
    resolved_dir = Path(base_dir).expanduser().resolve()
    lock_path = resolved_dir / filename
    return lock_path, (kind, str(lock_path).lower())


@contextmanager
def _named_process_lock(
    base_dir: Path,
    *,
    kind: Literal["lifecycle", "delete_exec"],
    filename: str,
    timeout_s: float = 15.0,
) -> Iterator[None]:
    lock_path, key = _lock_key(base_dir, kind, filename)

    stack = _thread_stack()
    if kind == "delete_exec" and any(k == "lifecycle" for k, _ in stack):
        raise RuntimeError(
            "Lock ordering violation: cannot acquire delete_execution_lock "
            "while holding lifecycle_operation_lock"
        )

    deadline = time.monotonic() + max(0.0, float(timeout_s))
    with _REGISTRY_GUARD:
        entry = _LOCK_ENTRIES.get(key)
        if entry is None:
            entry = _LockEntry(kind=kind, rlock=threading.RLock())
            _LOCK_ENTRIES[key] = entry

    remaining_thread_s = max(0.0, deadline - time.monotonic())
    if not entry.rlock.acquire(timeout=remaining_thread_s):
        raise TimeoutError(
            f"Timed out acquiring in-process {kind} lock for {lock_path} within {timeout_s:.2f}s"
        )

    pushed = False
    try:
        if entry.depth == 0:
            entry.fh = _open_and_lock_os_file(
                lock_path, deadline=deadline, timeout_s=float(timeout_s)
            )
        entry.depth += 1
        stack.append(key)
        pushed = True
    except BaseException:
        if pushed:
            stack.pop()
        entry.rlock.release()
        raise

    try:
        yield
    finally:
        if pushed:
            stack.pop()
        try:
            entry.depth -= 1
            if entry.depth == 0 and entry.fh is not None:
                fh = entry.fh
                entry.fh = None
                _unlock_and_close_os_file(fh)
        finally:
            entry.rlock.release()


@contextmanager
def lifecycle_operation_lock(base_dir: Path, *, timeout_s: float = 15.0) -> Iterator[None]:
    """Serialize dependency-introducing lifecycle operations across threads and processes."""
    with _named_process_lock(
        base_dir,
        kind="lifecycle",
        filename=".practice_lifecycle.lock",
        timeout_s=timeout_s,
    ):
        yield


@contextmanager
def delete_execution_lock(base_dir: Path, *, timeout_s: float = 15.0) -> Iterator[None]:
    """Serialize forward deletion stages, recovery, and two-phase cancellation cleanly."""
    with _named_process_lock(
        base_dir,
        kind="delete_exec",
        filename=".practice_delete_exec.lock",
        timeout_s=timeout_s,
    ):
        yield


def is_lifecycle_operation_lock_held(base_dir: Path) -> bool:
    """Return True iff the current thread holds lifecycle_operation_lock for base_dir."""
    _, key = _lock_key(base_dir, "lifecycle", ".practice_lifecycle.lock")
    return key in _thread_stack()


def is_delete_execution_lock_held(base_dir: Path) -> bool:
    """Return True iff the current thread holds delete_execution_lock for base_dir."""
    _, key = _lock_key(base_dir, "delete_exec", ".practice_delete_exec.lock")
    return key in _thread_stack()


def _practice_db_path(base_dir: Path) -> Path:
    return Path(base_dir).expanduser() / "practice.db"


def _run_ro_practice_query(base_dir: Path, fn, *, missing_table_msg: str):  # type: ignore[no-untyped-def]
    db_path = _practice_db_path(base_dir)
    if not db_path.is_file():
        return None

    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    last_exc: sqlite3.Error | None = None
    for attempt in range(_READ_RETRY_ATTEMPTS):
        try:
            with closing(sqlite3.connect(uri, uri=True, timeout=_BUSY_TIMEOUT_MS / 1000.0)) as conn:
                conn.row_factory = sqlite3.Row
                conn.execute(f"PRAGMA busy_timeout = {_BUSY_TIMEOUT_MS}")
                return fn(conn)
        except sqlite3.Error as exc:
            last_exc = exc
            msg = str(exc).lower()
            is_retryable = any(token in msg for token in ("locked", "busy", "no such table"))
            if not is_retryable or attempt == _READ_RETRY_ATTEMPTS - 1:
                raise TombstoneReadinessError(
                    f"{missing_table_msg} ({db_path}): {exc}"
                ) from exc
            time.sleep(_READ_RETRY_BASE_S * (2**attempt))

    raise TombstoneReadinessError(
        f"{missing_table_msg} ({db_path}): {last_exc}"
    )  # pragma: no cover


def is_run_pending_delete_outbox(base_dir: Path, run_id: str) -> bool:
    """Return True iff run_id currently has an active Stage 0 pending_deletes outbox row."""
    if not run_id:
        return False

    def _query(conn: sqlite3.Connection) -> bool:
        row = conn.execute(
            "SELECT 1 FROM pending_deletes WHERE run_id = ? LIMIT 1",
            (run_id,),
        ).fetchone()
        return row is not None

    result = _run_ro_practice_query(
        base_dir,
        _query,
        missing_table_msg="practice.db exists without initialized pending_deletes table",
    )
    return bool(result)


def list_pending_delete_run_ids(base_dir: Path) -> set[str]:
    """Return run IDs currently marked 'deleting' or queued in pending_deletes."""

    def _query(conn: sqlite3.Connection) -> set[str]:
        rows = conn.execute(
            """
            SELECT run_id FROM pending_deletes
            UNION
            SELECT run_id FROM run_curations WHERE curation_status = 'deleting'
            """
        ).fetchall()
        return {str(r["run_id"]) for r in rows}

    result = _run_ro_practice_query(
        base_dir,
        _query,
        missing_table_msg="practice.db exists without initialized pending_deletes/run_curations",
    )
    return result if result is not None else set()


def list_excluded_run_ids(base_dir: Path) -> set[str]:
    """Return run IDs currently soft-excluded in practice.db."""

    def _query(conn: sqlite3.Connection) -> set[str]:
        rows = conn.execute(
            "SELECT run_id FROM run_curations WHERE curation_status = 'excluded'"
        ).fetchall()
        return {str(r["run_id"]) for r in rows}

    result = _run_ro_practice_query(
        base_dir,
        _query,
        missing_table_msg="practice.db exists without initialized run_curations table",
    )
    return result if result is not None else set()


def assert_runs_not_deleting(base_dir: Path, run_ids: Iterable[str]) -> None:
    """Raise RunPendingDeletionError if any provided run_id is actively pending deletion."""
    targets = [str(rid) for rid in dict.fromkeys(run_ids) if rid]
    if not targets:
        return
    deleting = list_pending_delete_run_ids(base_dir)
    overlap = [rid for rid in targets if rid in deleting]
    if overlap:
        raise RunPendingDeletionError(overlap)


def check_ingestion_tombstone(
    base_dir: Path,
    run: CanonicalRun,
    source_path: Path | None,
    *,
    precomputed_telemetry_sha256: str | None = None,
) -> TombstoneMatch | None:
    """Two-phase lazy ingestion gate matching global run_id or comparability-scoped hashes."""
    comp_key = run.context.comparability_key()
    telemetry_sha = precomputed_telemetry_sha256 or compute_canonical_telemetry_sha256(run)
    # Old map keys and importer fingerprints are deletion-only aliases. Retain
    # conservative suppression when finalized history lacks original map casing.
    from vektor.storage.comparability import legacy_comparability_key

    legacy_key = legacy_comparability_key(run.context)
    legacy_telemetry_sha = compute_legacy_canonical_telemetry_sha256(run)

    def _query(conn: sqlite3.Connection) -> TombstoneMatch | None:
        row = conn.execute(
            """
            SELECT tombstone_id, run_id, comparability_key,
                   telemetry_sha256, raw_file_sha256, reason
            FROM deleted_tombstones
            WHERE status = 'active'
              AND (
                run_id = ?
                OR (
                    telemetry_sha256 IS NOT NULL
                    AND comparability_key IN (?, ?)
                    AND telemetry_sha256 IN (?, ?)
                )
              )
            ORDER BY CASE WHEN run_id = ? THEN 0 ELSE 1 END, created_at ASC, tombstone_id ASC
            LIMIT 1
            """,
            (run.run_id, comp_key, legacy_key, telemetry_sha, legacy_telemetry_sha, run.run_id),
        ).fetchone()
        if row is not None:
            matched_by: Literal["run_id", "telemetry_sha256", "raw_file_sha256"] = (
                "run_id" if str(row["run_id"]) == run.run_id else "telemetry_sha256"
            )
            return TombstoneMatch(
                tombstone_id=str(row["tombstone_id"]),
                run_id=str(row["run_id"]),
                comparability_key=str(row["comparability_key"]),
                matched_by=matched_by,
                reason=str(row["reason"]),
            )

        if source_path is None:
            return None

        src = Path(source_path)
        if not src.is_file():
            return None

        has_legacy = conn.execute(
            """
            SELECT 1 FROM deleted_tombstones
            WHERE status = 'active'
              AND telemetry_sha256 IS NULL
              AND raw_file_sha256 IS NOT NULL
              AND comparability_key IN (?, ?)
            LIMIT 1
            """,
            (comp_key, legacy_key),
        ).fetchone()
        if has_legacy is None:
            return None

        raw_sha = compute_file_raw_sha256(src)
        legacy_row = conn.execute(
            """
            SELECT tombstone_id, run_id, comparability_key, reason
            FROM deleted_tombstones
            WHERE status = 'active'
              AND telemetry_sha256 IS NULL
              AND raw_file_sha256 IS NOT NULL
              AND comparability_key IN (?, ?)
              AND raw_file_sha256 = ?
            ORDER BY created_at ASC, tombstone_id ASC
            LIMIT 1
            """,
            (comp_key, legacy_key, raw_sha),
        ).fetchone()
        if legacy_row is None:
            return None
        return TombstoneMatch(
            tombstone_id=str(legacy_row["tombstone_id"]),
            run_id=str(legacy_row["run_id"]),
            comparability_key=str(legacy_row["comparability_key"]),
            matched_by="raw_file_sha256",
            reason=str(legacy_row["reason"]),
        )

    return _run_ro_practice_query(
        base_dir,
        _query,
        missing_table_msg="practice.db exists without initialized deleted_tombstones table",
    )
