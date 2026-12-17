"""SQLite persistence for practice sessions and lifecycle operations."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from vektor.practice.cohorts import CohortStore
from vektor.practice.deletion_models import (
    AuditEventType,
    OutboxCorruptionError,
    PendingDeleteRecord,
    PendingDeleteStage,
    PinClearOutcomeStatus,
    PreDeleteSnapshot,
    ReceiptRestoreConflict,
    RestoreTombstoneReport,
    SourceFileDeletionResult,
    Stage1RecoveryMode,
    TombstoneAuditEvent,
    TombstoneNotFoundError,
    TombstoneRecord,
)
from vektor.practice.models import (
    AssignmentSource,
    CurationRecord,
    CurationStatus,
    PracticeSchemaCorruptError,
    PracticeSchemaVersionError,
    PracticeSessionRecord,
    SessionConflictError,
    SessionNotFoundError,
    SessionRunRecord,
    SessionSource,
    SessionStatus,
)
from vektor.practice.schema import create_practice_tables
from vektor.practice.tombstones import (
    RunPendingDeletionError,
    TombstoneReadinessError,
    ensure_lifecycle_guard_schema,
    ensure_tombstones_schema,
    lifecycle_operation_lock,
)
from vektor.watcher.db import Stage1ReceiptMarker

CURRENT_SCHEMA_VERSION = 2
MAX_OUTBOX_ATTEMPTS = 5
_SLICE1_TABLES = frozenset({"deleted_tombstones", "run_curations", "pending_deletes"})
_SLICE2_TABLES = frozenset({
    "practice_meta",
    "practice_sessions",
    "session_runs",
    "hypothesis_cohorts",
    "hypothesis_cohort_sessions",
    "hypothesis_cohort_runs",
    "pending_delete_checkpoints",
    "pending_pin_clears",
    "pending_watcher_requeues",
    "tombstone_file_outcomes",
    "tombstone_receipt_conflicts",
    "tombstone_audit_events",
})


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _connect(path: Path, *, mode: str) -> sqlite3.Connection:
    conn = sqlite3.connect(
        f"{path.as_uri()}?mode={mode}", uri=True, timeout=15, isolation_level=None
    )
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 15000")
        conn.execute("PRAGMA foreign_keys = ON")
        if mode != "ro":
            conn.execute("PRAGMA synchronous = NORMAL")
    except BaseException:
        conn.close()
        raise
    return conn


class PracticeStore:
    """Open or migrate a practice database under the shared lifecycle lock."""

    def __init__(self, db_path: Path | str, base_dir: Path | str | None = None) -> None:
        # absolute() preserves a leaf symlink for lstat to reject.
        self.db_path = Path(db_path).expanduser().absolute()
        self.base_dir = (
            self.db_path.parent if base_dir is None else Path(base_dir).expanduser().absolute()
        )
        try:
            if not stat.S_ISDIR(self.db_path.parent.lstat().st_mode):
                raise TombstoneReadinessError(f"Invalid practice directory: {self.db_path.parent}")
            with lifecycle_operation_lock(self.base_dir):
                from vektor.storage.comparability import assert_comparability_ready

                assert_comparability_ready(self.base_dir)
                self._initialize()
        except sqlite3.Error as exc:
            raise PracticeSchemaCorruptError(f"Cannot validate {self.db_path}: {exc}") from exc
        except OSError as exc:
            raise TombstoneReadinessError(f"Cannot access {self.db_path}: {exc}") from exc

    def _initialize(self) -> None:
        try:
            mode = self.db_path.lstat().st_mode
        except FileNotFoundError as exc:
            if not stat.S_ISDIR(self.db_path.parent.lstat().st_mode):
                raise TombstoneReadinessError(
                    f"Invalid practice directory: {self.db_path.parent}"
                ) from exc
            self._bootstrap()
            return
        if not stat.S_ISREG(mode):
            raise PracticeSchemaCorruptError(f"Expected a regular database file: {self.db_path}")

        with self.read() as conn:
            version = self._validate_existing_schema(conn)
            journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            if version == CURRENT_SCHEMA_VERSION:
                self._check_integrity(conn)
        if version < CURRENT_SCHEMA_VERSION:
            with self.write() as conn:
                self._install_schema(conn)
                self._check_integrity(conn, foreign_keys=True)
        if journal_mode != "wal":
            self._sweep_staging_files()
            self._enable_wal()

    @staticmethod
    def _validate_existing_schema(conn: sqlite3.Connection) -> int:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > CURRENT_SCHEMA_VERSION:
            raise PracticeSchemaVersionError(f"Unsupported practice schema version {version}")
        if version < 0:
            raise PracticeSchemaCorruptError(f"Invalid practice schema version {version}")
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        has_metadata = "practice_meta" in tables
        if has_metadata:
            row = conn.execute(
                "SELECT value_json FROM practice_meta WHERE key = 'schema_version'"
            ).fetchone()
            try:
                metadata_version = json.loads(row[0]) if row is not None else None
            except (ValueError, TypeError) as exc:
                raise PracticeSchemaCorruptError("Invalid schema version metadata") from exc
            if type(metadata_version) is int and metadata_version > CURRENT_SCHEMA_VERSION:
                raise PracticeSchemaVersionError(
                    f"Unsupported practice schema version {metadata_version}"
                )
            if type(metadata_version) is not int or version == 0 or metadata_version != version:
                raise PracticeSchemaCorruptError("Schema metadata disagrees with user_version")
        elif version != 0:
            raise PracticeSchemaCorruptError("Versioned practice database has no schema metadata")

        if version == CURRENT_SCHEMA_VERSION:
            if missing := (_SLICE1_TABLES | _SLICE2_TABLES) - tables:
                raise PracticeSchemaCorruptError(
                    f"Missing practice tables: {', '.join(sorted(missing))}"
                )
        elif missing := _SLICE1_TABLES - tables:
            raise TombstoneReadinessError(
                f"Missing lifecycle guard tables: {', '.join(sorted(missing))}"
            )
        elif (_SLICE2_TABLES - {"practice_meta"}) & tables:
            raise PracticeSchemaCorruptError("Practice database contains a partial v2 schema")
        return version

    @property
    def _staging_prefix(self) -> str:
        return f".{self.db_path.name}.init."

    def _sweep_staging_files(self) -> None:
        for path in self.db_path.parent.glob(f"{self._staging_prefix}*"):
            if stat.S_ISREG(path.lstat().st_mode):
                path.unlink()

    def _bootstrap(self) -> None:
        self._sweep_staging_files()
        fd, name = tempfile.mkstemp(dir=self.db_path.parent, prefix=self._staging_prefix)
        os.close(fd)
        staging = Path(name)
        try:
            with closing(_connect(staging, mode="rw")) as conn:
                conn.execute("PRAGMA journal_mode = DELETE")
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    self._install_schema(conn)
                self._check_integrity(conn, foreign_keys=True)
            os.replace(staging, self.db_path)
        finally:
            staging.unlink(missing_ok=True)
        self._enable_wal()

    @staticmethod
    def _install_schema(conn: sqlite3.Connection) -> None:
        ensure_tombstones_schema(conn)
        ensure_lifecycle_guard_schema(conn)
        create_practice_tables(conn)
        conn.execute(
            """
            INSERT INTO practice_meta (key, value_json, updated_at) VALUES ('schema_version', ?, ?)
            ON CONFLICT (key) DO UPDATE SET value_json = excluded.value_json,
                                           updated_at = excluded.updated_at
            """,
            (str(CURRENT_SCHEMA_VERSION), _now()),
        )
        conn.execute(f"PRAGMA user_version = {CURRENT_SCHEMA_VERSION}")

    @staticmethod
    def _check_integrity(conn: sqlite3.Connection, *, foreign_keys: bool = False) -> None:
        if [row[0] for row in conn.execute("PRAGMA quick_check")] != ["ok"]:
            raise PracticeSchemaCorruptError("Practice database failed SQLite quick_check")
        if foreign_keys and conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise PracticeSchemaCorruptError("Practice database has invalid foreign keys")

    def _enable_wal(self) -> None:
        with closing(_connect(self.db_path, mode="rw")) as conn:
            if conn.execute("PRAGMA journal_mode = WAL").fetchone()[0] != "wal":
                raise TombstoneReadinessError("Could not enable WAL for practice database")

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        with closing(_connect(self.db_path, mode="ro")) as conn:
            yield conn

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        with closing(_connect(self.db_path, mode="rw")) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn

    def get_schema_version(self) -> int:
        with self.read() as conn:
            return conn.execute("PRAGMA user_version").fetchone()[0]

    @staticmethod
    def _get_session(conn: sqlite3.Connection, session_id: str) -> PracticeSessionRecord:
        row = conn.execute(
            "SELECT * FROM practice_sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
        if row is None:
            raise SessionNotFoundError(session_id)
        return PracticeSessionRecord.model_validate(dict(row))

    @staticmethod
    def _insert_session(
        conn: sqlite3.Connection,
        player_id: str,
        comparability_key: str,
        title: str,
        *,
        notes: str | None,
        source: SessionSource,
        status: SessionStatus,
        started_at: str,
        now: str,
    ) -> PracticeSessionRecord:
        if not title.strip():
            raise ValueError("Practice session title is required")
        row = conn.execute(
            """
            INSERT INTO practice_sessions (
                session_id, player_id, comparability_key, title, status, source,
                started_at, ended_at, notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            RETURNING *
            """,
            (
                str(uuid4()), player_id, comparability_key, title.strip(), status, source,
                started_at, now if status == "closed" else None, notes, now, now,
            ),
        ).fetchone()
        return PracticeSessionRecord.model_validate(dict(row))

    def create_session(
        self,
        player_id: str,
        comparability_key: str,
        title: str,
        *,
        source: SessionSource = "manual",
        notes: str | None = None,
        close_existing: bool = False,
        focus: tuple[str, str] | None = None,
    ) -> PracticeSessionRecord:
        with self.write() as conn:
            opened = conn.execute(
                """
                SELECT session_id FROM practice_sessions
                WHERE player_id = ? AND comparability_key = ? AND status = 'open'
                """,
                (player_id, comparability_key),
            ).fetchone()
            now = _now()
            if opened is not None:
                if not close_existing:
                    raise SessionConflictError("An open session already exists for this context")
                self._close_session(conn, opened["session_id"], now)
            session = self._insert_session(
                conn, player_id, comparability_key, title,
                notes=notes, source=source, status="open", started_at=now, now=now,
            )
            if focus is not None:
                hypothesis_id, map_uid = focus
                CohortStore.attach_focused_session(
                    conn, hypothesis_id, comparability_key, session.session_id, map_uid,
                )
            return session

    def get_session(self, session_id: str) -> PracticeSessionRecord:
        with self.read() as conn:
            return self._get_session(conn, session_id)

    def list_sessions(
        self,
        *,
        player_id: str | None = None,
        comparability_key: str | None = None,
        status: SessionStatus | None = None,
    ) -> list[PracticeSessionRecord]:
        filters = {
            "player_id": player_id,
            "comparability_key": comparability_key,
            "status": status,
        }
        active_filters = {field: value for field, value in filters.items() if value is not None}
        where = " AND ".join(f"{field} = ?" for field in active_filters) or "1"
        with self.read() as conn:
            rows = conn.execute(
                f"SELECT * FROM practice_sessions WHERE {where} "
                "ORDER BY started_at DESC, session_id",
                tuple(active_filters.values()),
            )
            return [PracticeSessionRecord.model_validate(dict(row)) for row in rows]

    @staticmethod
    def _close_session(conn: sqlite3.Connection, session_id: str, ended_at: str) -> None:
        conn.execute(
            """
            UPDATE practice_sessions SET status = 'closed', ended_at = ?, updated_at = ?
            WHERE session_id = ? AND status = 'open'
            """,
            (ended_at, ended_at, session_id),
        )

    def close_session(self, session_id: str) -> PracticeSessionRecord:
        with self.write() as conn:
            self._close_session(conn, session_id, _now())
            return self._get_session(conn, session_id)

    def rename_session(self, session_id: str, title: str) -> PracticeSessionRecord:
        if not title.strip():
            raise ValueError("Practice session title is required")
        with self.write() as conn:
            conn.execute(
                "UPDATE practice_sessions SET title = ?, updated_at = ? WHERE session_id = ?",
                (title.strip(), _now(), session_id),
            )
            return self._get_session(conn, session_id)

    def split_session(
        self, session_id: str, run_ids: Sequence[str], *, title: str, notes: str | None = None
    ) -> PracticeSessionRecord:
        selected = set(run_ids)
        with self.write() as conn:
            source = self._get_session(conn, session_id)
            assigned = {
                row["run_id"]: row["assigned_at"]
                for row in conn.execute(
                    "SELECT run_id, assigned_at FROM session_runs WHERE session_id = ?",
                    (session_id,),
                )
            }
            if not selected or len(selected) != len(run_ids) or not selected < assigned.keys():
                raise SessionConflictError("Split must partition the session into two groups")
            now = _now()
            split = self._insert_session(
                conn, source.player_id, source.comparability_key, title,
                notes=notes, source="split", status="closed",
                started_at=min(assigned[run_id] for run_id in selected), now=now,
            )
            conn.executemany(
                "UPDATE session_runs SET session_id = ?, assigned_by = 'split' WHERE run_id = ?",
                [(split.session_id, run_id) for run_id in run_ids],
            )
            return split

    def assign_run_to_session(
        self,
        run_id: str,
        session_id: str,
        comparability_key: str,
        *,
        assigned_by: AssignmentSource = "manual",
    ) -> SessionRunRecord:
        with self.write() as conn:
            session = self._get_session(conn, session_id)
            if session.comparability_key != comparability_key:
                raise SessionConflictError("Run and session have different comparability keys")
            if (current := self._get_run_session(conn, run_id)) is not None and (
                assigned_by == "auto" or current.session_id == session_id
            ):
                return current
            row = conn.execute(
                """
                INSERT INTO session_runs (run_id, session_id, comparability_key,
                                          assigned_by, assigned_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (run_id) DO UPDATE SET
                    session_id = excluded.session_id,
                    comparability_key = excluded.comparability_key,
                    assigned_by = excluded.assigned_by,
                    assigned_at = excluded.assigned_at
                RETURNING *
                """,
                (run_id, session_id, comparability_key, assigned_by, _now()),
            ).fetchone()
            return SessionRunRecord.model_validate(dict(row))

    @staticmethod
    def _get_run_session(conn: sqlite3.Connection, run_id: str) -> SessionRunRecord | None:
        row = conn.execute("SELECT * FROM session_runs WHERE run_id = ?", (run_id,)).fetchone()
        return SessionRunRecord.model_validate(dict(row)) if row is not None else None

    def get_run_session(self, run_id: str) -> SessionRunRecord | None:
        with self.read() as conn:
            return self._get_run_session(conn, run_id)

    def list_session_run_ids(self, session_id: str) -> list[str]:
        with self.read() as conn:
            self._get_session(conn, session_id)
            return [
                row[0] for row in conn.execute(
                    "SELECT run_id FROM session_runs WHERE session_id = ?"
                    " ORDER BY assigned_at, run_id",
                    (session_id,),
                )
            ]

    def list_assigned_run_ids(self) -> set[str]:
        with self.read() as conn:
            return {row[0] for row in conn.execute("SELECT run_id FROM session_runs")}

    def backfill_session(
        self, player_id: str, comparability_key: str, title: str, run_ids: Sequence[str]
    ) -> PracticeSessionRecord | None:
        with self.write() as conn:
            assigned = {row[0] for row in conn.execute("SELECT run_id FROM session_runs")}
            unassigned = [run_id for run_id in dict.fromkeys(run_ids) if run_id not in assigned]
            if not unassigned:
                return None
            now = _now()
            session = self._insert_session(
                conn, player_id, comparability_key, title,
                notes=None, source="backfill", status="closed", started_at=now, now=now,
            )
            conn.executemany(
                """
                INSERT INTO session_runs (run_id, session_id, comparability_key,
                                          assigned_by, assigned_at)
                VALUES (?, ?, ?, 'backfill', ?)
                """,
                [(run_id, session.session_id, comparability_key, now) for run_id in unassigned],
            )
            return session

    def set_curation(
        self,
        run_id: str,
        curation_status: CurationStatus,
        *,
        reason: str | None = None,
        notes: str | None = None,
    ) -> CurationRecord:
        now = _now()
        with self.write() as conn:
            row = conn.execute(
                """
                INSERT INTO run_curations VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (run_id) DO UPDATE SET
                    curation_status = excluded.curation_status, reason = excluded.reason,
                    notes = excluded.notes, updated_at = excluded.updated_at
                RETURNING *
                """,
                (run_id, curation_status, reason, notes, now, now),
            ).fetchone()
            return CurationRecord.model_validate(dict(row))

    def get_curation(self, run_id: str) -> CurationRecord | None:
        with self.read() as conn:
            row = conn.execute("SELECT * FROM run_curations WHERE run_id = ?", (run_id,)).fetchone()
            return CurationRecord.model_validate(dict(row)) if row is not None else None

    def list_excluded_run_ids(self) -> set[str]:
        with self.read() as conn:
            return {
                row[0] for row in conn.execute(
                    "SELECT run_id FROM run_curations WHERE curation_status = 'excluded'"
                )
            }

    def session_memberships(self, comparability_key: str) -> dict[str, str]:
        with self.read() as conn:
            return {
                row["run_id"]: row["session_id"] for row in conn.execute(
                    "SELECT run_id, session_id FROM session_runs WHERE comparability_key = ?",
                    (comparability_key,),
                )
            }

    def record_pending_delete_tx(self, tombstone_id: str, snapshot: PreDeleteSnapshot) -> None:
        now = _now()
        paths = json.dumps(snapshot.source_paths)
        with self.write() as conn:
            conn.execute(
                """
                INSERT INTO deleted_tombstones (
                    tombstone_id, run_id, comparability_key, telemetry_sha256, raw_file_sha256,
                    source_paths_json, reason, deleted_at, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    tombstone_id, snapshot.run_id, snapshot.comparability_key,
                    snapshot.telemetry_sha256, snapshot.raw_file_sha256, paths, snapshot.reason,
                    now, now,
                ),
            )
            conn.execute(
                """
                INSERT INTO pending_deletes (
                    run_id, tombstone_id, stage, force_delete, delete_source_file,
                    source_paths_json,
                    pre_delete_snapshot_json, created_at, updated_at
                ) VALUES (?, ?, 'recorded', ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot.run_id, tombstone_id, snapshot.force_delete,
                    snapshot.delete_source_file, paths, snapshot.model_dump_json(), now, now,
                ),
            )
            self._ensure_checkpoint(conn, snapshot.run_id)
            conn.execute(
                """
                INSERT INTO run_curations VALUES (?, 'deleting', ?, NULL, ?, ?)
                ON CONFLICT (run_id) DO UPDATE SET curation_status = 'deleting',
                    updated_at = excluded.updated_at
                """,
                (snapshot.run_id, snapshot.reason, now, now),
            )

    @staticmethod
    def _ensure_checkpoint(conn: sqlite3.Connection, run_id: str) -> None:
        conn.execute(
            """
            INSERT INTO pending_delete_checkpoints (run_id, tombstone_id, updated_at)
            SELECT run_id, tombstone_id, ? FROM pending_deletes WHERE run_id = ?
            ON CONFLICT (run_id) DO NOTHING
            """,
            (_now(), run_id),
        )

    @staticmethod
    def _set_pending_stage(
        conn: sqlite3.Connection,
        run_id: str,
        stage: PendingDeleteStage,
        detail: str | None = None,
    ) -> None:
        conn.execute(
            "UPDATE pending_deletes SET stage = ?, updated_at = ?, last_error = ? WHERE run_id = ?",
            (stage, _now(), detail, run_id),
        )

    def mark_watcher_tombstoning_tx(self, run_id: str, target_paths: Sequence[str]) -> None:
        with self.write() as conn:
            self._ensure_checkpoint(conn, run_id)
            conn.execute(
                """
                UPDATE pending_delete_checkpoints SET stage1_target_paths_json = ?, updated_at = ?
                WHERE run_id = ?
                """,
                (json.dumps(target_paths), _now(), run_id),
            )
            self._set_pending_stage(conn, run_id, "watcher_tombstoning")

    def mark_watcher_tombstoned_tx(
        self,
        run_id: str,
        markers: Sequence[Stage1ReceiptMarker],
        *,
        watcher_revision: int | None,
        recovery_mode: Stage1RecoveryMode,
        audit_event: TombstoneAuditEvent | None = None,
    ) -> None:
        with self.write() as conn:
            self._ensure_checkpoint(conn, run_id)
            conn.execute(
                """
                UPDATE pending_delete_checkpoints
                SET stage1_markers_json = ?, stage1_watcher_revision = ?,
                    stage1_recovery_mode = ?, updated_at = ?
                WHERE run_id = ?
                """,
                (
                    json.dumps([marker.model_dump(mode="json") for marker in markers]),
                    watcher_revision, recovery_mode, _now(), run_id,
                ),
            )
            self._set_pending_stage(conn, run_id, "watcher_tombstoned")
            if audit_event is not None:
                self._write_audit_event(conn, audit_event)

    def mark_stage1_conflict_tx(
        self,
        run_id: str,
        conflicts: Sequence[ReceiptRestoreConflict],
        *,
        detail: str,
        audit_event: TombstoneAuditEvent,
    ) -> None:
        with self.write() as conn:
            self._set_pending_stage(conn, run_id, "stage1_conflict", detail)
            self._write_receipt_conflicts(conn, conflicts)
            self._write_audit_event(conn, audit_event)

    def mark_core_deleted_tx(
        self, run_id: str, tombstone_id: str, *, snapshot: PreDeleteSnapshot | None = None,
        audit_event: TombstoneAuditEvent | None = None,
    ) -> None:
        with self.write() as conn:
            conn.execute(
                "UPDATE deleted_tombstones SET status = 'active', deleted_at = ? "
                "WHERE tombstone_id = ? AND status = 'pending'",
                (_now(), tombstone_id),
            )
            self._set_pending_stage(conn, run_id, "core_deleted")
            if snapshot is not None:
                conn.execute(
                    "UPDATE pending_deletes SET pre_delete_snapshot_json = ? WHERE run_id = ?",
                    (snapshot.model_dump_json(), run_id),
                )
                conn.executemany(
                    "DELETE FROM hypothesis_cohorts WHERE hypothesis_id = ?",
                    [(hid,) for hid in snapshot.candidate_cascaded_hypothesis_ids],
                )
                conn.executemany(
                    """
                    UPDATE hypothesis_cohorts SET status_sync = 'in_sync', pre_verify_status = NULL,
                        verification_nonce = NULL, verification_followup_ids_json = '[]',
                        expected_verdict_status = NULL, observed_terminal_status = NULL,
                        target_status = NULL, last_verified_at = NULL, completed_at = NULL,
                        started_testing_at = NULL, focus_session_id = NULL, focused_map_uid = NULL,
                        acknowledged_at = NULL, acknowledge_note = NULL, last_error = NULL,
                        updated_at = ? WHERE hypothesis_id = ?
                    """,
                    [(_now(), hid) for hid in snapshot.candidate_invalidated_hypothesis_ids],
                )
            if audit_event is not None:
                self._write_audit_event(conn, audit_event)

    def upgrade_pending_delete_tx(
        self, pending: PendingDeleteRecord, snapshot: PreDeleteSnapshot
    ) -> None:
        stage = pending.stage
        if stage == "citation_conflict" and snapshot.force_delete:
            stage = "watcher_tombstoned"
        if (
            stage == "source_unlinked" and not pending.delete_source_file
            and snapshot.delete_source_file
        ):
            stage = "core_deleted"
        with self.write() as conn:
            conn.execute(
                """
                UPDATE pending_deletes SET force_delete = ?, delete_source_file = ?, stage = ?,
                    pre_delete_snapshot_json = ?, updated_at = ? WHERE run_id = ?
                """,
                (snapshot.force_delete, snapshot.delete_source_file, stage,
                 snapshot.model_dump_json(), _now(), pending.run_id),
            )

    def mark_citation_conflict_tx(self, run_id: str, error_msg: str) -> None:
        with self.write() as conn:
            self._set_pending_stage(conn, run_id, "citation_conflict", error_msg)

    def record_file_outcomes_and_advance_stage_tx(
        self,
        run_id: str,
        tombstone_id: str,
        outcomes: Sequence[SourceFileDeletionResult],
        *,
        next_stage: PendingDeleteStage,
        last_error: str | None = None,
    ) -> None:
        with self.write() as conn:
            conn.executemany(
                """
                INSERT INTO tombstone_file_outcomes (
                    tombstone_id, file_path, file_kind, status, detail, attempt_count, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (tombstone_id, file_path) DO UPDATE SET
                    status = excluded.status, detail = excluded.detail,
                    attempt_count = tombstone_file_outcomes.attempt_count + excluded.attempt_count,
                    updated_at = excluded.updated_at
                """,
                [
                    (tombstone_id, item.file_path, item.file_kind, item.status, item.detail,
                     int(item.status == "failed_transient"), _now())
                    for item in outcomes
                ],
            )
            self._set_pending_stage(conn, run_id, next_stage, last_error)

    def finalize_pending_delete_tx(
        self, run_id: str, tombstone_id: str, snapshot: PreDeleteSnapshot
    ) -> str | None:
        with self.write() as conn:
            clear_id = self._queue_pin_clear(conn, tombstone_id, snapshot)
            conn.execute("DELETE FROM session_runs WHERE run_id = ?", (run_id,))
            conn.execute("DELETE FROM hypothesis_cohort_runs WHERE run_id = ?", (run_id,))
            conn.execute("DELETE FROM run_curations WHERE run_id = ?", (run_id,))
            conn.execute("DELETE FROM pending_deletes WHERE run_id = ?", (run_id,))
            return clear_id

    @staticmethod
    def _queue_pin_clear(
        conn: sqlite3.Connection, tombstone_id: str, snapshot: PreDeleteSnapshot
    ) -> str | None:
        plan = snapshot.planned_pin_clear
        if plan is None:
            return None
        clear_id, now = str(uuid4()), _now()
        identity = plan.stage0_pin_identity
        conn.execute(
            """
            INSERT INTO pending_pin_clears (
                clear_id, tombstone_id, map_uid, comparability_key,
                target_hypothesis_ids_json, clear_if_empty_comp,
                stage0_pin_identity_mode, stage0_pin_generation_id, stage0_pin_capture_status,
                stage0_prefs_path, stage0_pin_comparability_key, stage0_pin_hypothesis_id,
                stage0_pin_updated_at, stage0_pin_sha256, stage0_capture_detail, reason,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                clear_id, tombstone_id, plan.map_uid, plan.comparability_key,
                json.dumps(plan.target_hypothesis_ids), plan.clear_if_empty_comp,
                identity.identity_mode, identity.generation_id, identity.capture_status,
                identity.prefs_path, identity.comparability_key, identity.hypothesis_id,
                identity.updated_at, identity.pin_sha256, identity.capture_detail, plan.reason,
                now, now,
            ),
        )
        return clear_id

    def mark_cancelling_tx(
        self, run_id: str, *, pre_cancel_stage: PendingDeleteStage | None
    ) -> None:
        with self.write() as conn:
            self._ensure_checkpoint(conn, run_id)
            conn.execute(
                """
                UPDATE pending_delete_checkpoints SET pre_cancel_stage = ?, updated_at = ?
                WHERE run_id = ?
                """,
                (pre_cancel_stage, _now(), run_id),
            )
            self._set_pending_stage(conn, run_id, "cancelling")

    def complete_cancel_pending_delete_tx(
        self,
        run_id: str,
        tombstone_id: str,
        snapshot: PreDeleteSnapshot,
        *,
        conflicts: Sequence[ReceiptRestoreConflict] = (),
        supersede_stage1_conflicts: bool = False,
        audit_event: TombstoneAuditEvent | None = None,
        resolution_audit: TombstoneAuditEvent | None = None,
    ) -> None:
        with self.write() as conn:
            if snapshot.prior_curation_exists:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO run_curations VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id, snapshot.prior_curation_status, snapshot.prior_curation_reason,
                        snapshot.prior_curation_notes, snapshot.prior_curation_created_at,
                        snapshot.prior_curation_updated_at,
                    ),
                )
            else:
                conn.execute("DELETE FROM run_curations WHERE run_id = ?", (run_id,))
            if snapshot.prior_session_id is not None:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO session_runs VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        run_id, snapshot.prior_session_id, snapshot.comparability_key,
                        snapshot.prior_session_assigned_by, snapshot.prior_session_assigned_at,
                    ),
                )
            else:
                conn.execute("DELETE FROM session_runs WHERE run_id = ?", (run_id,))
            if supersede_stage1_conflicts:
                conn.execute(
                    """
                    UPDATE tombstone_receipt_conflicts SET resolution = 'superseded_by_cancel'
                    WHERE tombstone_id = ?
                        AND conflict_phase IN ('stage1_precheck', 'stage1_recovery')
                        AND resolution = 'unresolved'
                    """,
                    (tombstone_id,),
                )
            self._write_receipt_conflicts(conn, conflicts)
            if audit_event is not None:
                self._write_audit_event(conn, audit_event)
            if resolution_audit is not None:
                self._write_audit_event(conn, resolution_audit)
            conn.execute(
                "UPDATE deleted_tombstones SET status = 'cancelled' WHERE tombstone_id = ?",
                (tombstone_id,),
            )
            conn.execute("DELETE FROM pending_deletes WHERE run_id = ?", (run_id,))

    def mark_reconcile_failed_tx(
        self, run_id: str, *, detail: str, audit_event: TombstoneAuditEvent | None = None
    ) -> None:
        with self.write() as conn:
            self._set_pending_stage(conn, run_id, "reconcile_failed", detail)
            if audit_event is not None:
                self._write_audit_event(conn, audit_event)

    @staticmethod
    def _write_audit_event(conn: sqlite3.Connection, event: TombstoneAuditEvent) -> None:
        conn.execute(
            """
            INSERT INTO tombstone_audit_events VALUES (
                :event_id, :tombstone_id, :run_id, :event_type, :recovery_mode,
                :detail, :metadata_json, :created_at
            )
            """,
            event.model_dump(),
        )

    @staticmethod
    def _write_receipt_conflicts(
        conn: sqlite3.Connection, conflicts: Sequence[ReceiptRestoreConflict]
    ) -> None:
        conn.executemany(
            """
            INSERT INTO tombstone_receipt_conflicts VALUES (
                :conflict_id, :tombstone_id, :run_id, :source_path, :conflict_phase,
                :expected_stage1_revision, :actual_watcher_revision, :expected_stage1_updated_at,
                :actual_status, :actual_last_error, :actual_updated_at, :detail, :resolution,
                :created_at
            )
            """,
            [{**item.model_dump(), "created_at": _now()} for item in conflicts],
        )

    @staticmethod
    def _pending_record(row: sqlite3.Row) -> PendingDeleteRecord:
        data = dict(row)
        try:
            data["stage1_target_paths"] = json.loads(data.pop("stage1_target_paths_json") or "[]")
            data["stage1_markers"] = json.loads(data.pop("stage1_markers_json") or "[]")
            return PendingDeleteRecord.model_validate(data)
        except ValueError as exc:
            raise OutboxCorruptionError(f"Invalid checkpoint for {data['run_id']}: {exc}") from exc

    _PENDING_SELECT = """
        SELECT p.*, c.stage1_target_paths_json, c.stage1_markers_json, c.stage1_watcher_revision,
               c.stage1_recovery_mode, c.pre_cancel_stage
        FROM pending_deletes AS p LEFT JOIN pending_delete_checkpoints AS c USING (run_id)
    """

    def get_pending_delete(self, run_id: str) -> PendingDeleteRecord | None:
        with self.read() as conn:
            row = conn.execute(self._PENDING_SELECT + " WHERE p.run_id = ?", (run_id,)).fetchone()
            return self._pending_record(row) if row is not None else None

    def get_pending_stage(self, run_id: str) -> str | None:
        with self.read() as conn:
            row = conn.execute(
                "SELECT stage FROM pending_deletes WHERE run_id = ?", (run_id,)
            ).fetchone()
            return row[0] if row is not None else None

    def list_pending_delete_ids(self) -> list[tuple[str, str]]:
        with self.read() as conn:
            return [
                (row["run_id"], row["tombstone_id"]) for row in conn.execute(
                    "SELECT run_id, tombstone_id FROM pending_deletes ORDER BY created_at, run_id"
                )
            ]

    def list_pending_deletes(self) -> list[PendingDeleteRecord]:
        with self.read() as conn:
            return [
                self._pending_record(row) for row in conn.execute(
                    self._PENDING_SELECT + " ORDER BY p.created_at, p.run_id"
                )
            ]

    @staticmethod
    def _tombstone_record(row: sqlite3.Row) -> TombstoneRecord:
        data = dict(row)
        data["source_paths"] = json.loads(data.pop("source_paths_json"))
        return TombstoneRecord.model_validate(data)

    def list_tombstones(self, *, status: str | None = None) -> list[TombstoneRecord]:
        with self.read() as conn:
            return [
                self._tombstone_record(row) for row in conn.execute(
                    "SELECT * FROM deleted_tombstones WHERE (? IS NULL OR status = ?)"
                    " ORDER BY created_at DESC, tombstone_id",
                    (status, status),
                )
            ]

    def get_active_tombstone(self, run_id: str) -> TombstoneRecord | None:
        with self.read() as conn:
            row = conn.execute(
                "SELECT * FROM deleted_tombstones WHERE run_id = ? AND status = 'active' "
                "ORDER BY created_at DESC, tombstone_id LIMIT 1",
                (run_id,),
            ).fetchone()
            return self._tombstone_record(row) if row is not None else None

    def list_tombstone_file_outcomes(self, tombstone_id: str) -> list[SourceFileDeletionResult]:
        with self.read() as conn:
            return [
                SourceFileDeletionResult.model_validate(dict(row)) for row in conn.execute(
                    "SELECT * FROM tombstone_file_outcomes WHERE tombstone_id = ? "
                    "ORDER BY file_path",
                    (tombstone_id,),
                )
            ]

    def list_receipt_conflicts(self, tombstone_id: str) -> list[ReceiptRestoreConflict]:
        with self.read() as conn:
            return [
                ReceiptRestoreConflict.model_validate(dict(row)) for row in conn.execute(
                    "SELECT * FROM tombstone_receipt_conflicts WHERE tombstone_id = ? "
                    "ORDER BY created_at, conflict_id",
                    (tombstone_id,),
                )
            ]

    def list_tombstone_audit_events(self, tombstone_id: str) -> list[TombstoneAuditEvent]:
        with self.read() as conn:
            return [
                TombstoneAuditEvent.model_validate(dict(row)) for row in conn.execute(
                    "SELECT * FROM tombstone_audit_events WHERE tombstone_id = ? "
                    "ORDER BY created_at, event_id",
                    (tombstone_id,),
                )
            ]

    def restore_tombstone_tx(
        self, tombstone_id: str, *, reason: str, requeue_watcher: bool
    ) -> RestoreTombstoneReport:
        if not reason.strip():
            raise ValueError("A tombstone restore reason is required")
        with self.write() as conn:
            row = conn.execute(
                "SELECT * FROM deleted_tombstones WHERE tombstone_id = ?", (tombstone_id,)
            ).fetchone()
            if row is None:
                raise TombstoneNotFoundError(tombstone_id)
            related = conn.execute(
                """
                WITH matches AS (
                    SELECT t.*, (t.tombstone_id = :tombstone_id OR (
                        t.comparability_key = :comparability_key AND (
                            t.telemetry_sha256 = :telemetry_sha256 OR (
                            :telemetry_sha256 IS NULL AND t.telemetry_sha256 IS NULL
                            AND t.raw_file_sha256 = :raw_file_sha256)))) IS TRUE AS same_capture
                    FROM deleted_tombstones t
                )
                SELECT t.*, EXISTS(SELECT 1 FROM pending_deletes p
                    WHERE p.run_id = t.run_id OR p.tombstone_id = t.tombstone_id) AS deleting
                FROM matches t WHERE t.tombstone_id = :tombstone_id OR (
                    t.status IN ('active', 'pending') AND (t.run_id = :run_id OR t.same_capture))
                ORDER BY t.created_at, t.tombstone_id
                """, dict(row),
            ).fetchall()
            blocked = [item["run_id"] for item in related if item["deleting"]]
            if blocked:
                raise RunPendingDeletionError(blocked)
            if row["status"] not in ("active", "restored"):
                raise ValueError("Only completed deletions can be restored")
            already_restored = row["status"] == "restored"
            now = _now()
            affected = [row] if already_restored else [
                item for item in related if item["status"] == "active" and item["same_capture"]
            ]
            conn.executemany(
                "UPDATE deleted_tombstones SET status = 'restored', restored_at = ?, "
                "restore_reason = ? WHERE tombstone_id = ? AND status = 'active'",
                [(now, reason, item["tombstone_id"]) for item in affected],
            )
            unblocked = not any(
                item["status"] == "pending" or (
                    item["status"] == "active" and (already_restored or not item["same_capture"])
                )
                for item in related
            )
            if requeue_watcher and unblocked:
                conn.executemany(
                    """
                    INSERT INTO pending_watcher_requeues (
                        requeue_id, tombstone_id, run_id, status, created_at, updated_at
                    ) SELECT ?, ?, ?, 'pending', ?, ? WHERE NOT EXISTS (
                        SELECT 1 FROM pending_watcher_requeues WHERE tombstone_id = ?
                    )
                    """,
                    [(str(uuid4()), item["tombstone_id"], item["run_id"], now, now,
                      item["tombstone_id"]) for item in affected],
                )
            requeue = conn.execute(
                "SELECT requeue_id, status FROM pending_watcher_requeues WHERE tombstone_id = ?",
                (tombstone_id,),
            ).fetchone()
            return RestoreTombstoneReport(
                tombstone_id=tombstone_id, run_id=row["run_id"], restored=not already_restored,
                already_restored=already_restored, future_ingestion_unblocked=unblocked,
                restored_tombstone_ids=tuple(
                    item["tombstone_id"] for item in affected if item["status"] == "active"
                ),
                requeue_status=requeue["status"] if requeue is not None else "not_requested",
                requeue_id=requeue["requeue_id"] if requeue is not None else None,
            )

    def list_pending_outbox_items(self) -> tuple[list[sqlite3.Row], list[sqlite3.Row]]:
        with self.read() as conn:
            pins = conn.execute(
                "SELECT p.*, t.run_id FROM pending_pin_clears p "
                "JOIN deleted_tombstones t USING (tombstone_id) "
                "WHERE p.status = 'pending' ORDER BY p.created_at, p.clear_id"
            ).fetchall()
            requeues = conn.execute(
                "SELECT q.*, t.source_paths_json, EXISTS ("
                " SELECT 1 FROM deleted_tombstones s WHERE s.tombstone_id != t.tombstone_id"
                " AND (s.run_id = t.run_id OR (s.comparability_key = t.comparability_key AND ("
                " s.telemetry_sha256 = t.telemetry_sha256 OR (s.telemetry_sha256 IS NULL AND"
                " t.telemetry_sha256 IS NULL AND s.raw_file_sha256 = t.raw_file_sha256))))"
                " AND (s.status IN ('active', 'pending') OR (s.status = 'restored'"
                " AND s.created_at > q.created_at))) AS superseded FROM pending_watcher_requeues q "
                "JOIN deleted_tombstones t USING (tombstone_id) "
                "WHERE q.status = 'pending' ORDER BY q.created_at, q.requeue_id"
            ).fetchall()
            return pins, requeues

    def pin_clear_status(self, tombstone_id: str) -> PinClearOutcomeStatus:
        with self.read() as conn:
            row = conn.execute(
                "SELECT status FROM pending_pin_clears WHERE tombstone_id = ?", (tombstone_id,)
            ).fetchone()
            return row["status"] if row is not None else "not_needed"

    def record_pin_clear_resolution_tx(
        self,
        clear_id: str,
        *,
        status: PinClearOutcomeStatus,
        resolution_code: str,
        observed_pin_json: str | None = None,
        detail: str | None = None,
        audit_event: TombstoneAuditEvent | None = None,
    ) -> PinClearOutcomeStatus:
        with self.write() as conn:
            row = conn.execute(
                """
                UPDATE pending_pin_clears SET
                    status = CASE WHEN ? = 'pending' AND attempt_count + 1 >= ?
                                  THEN 'failed' ELSE ? END,
                    attempt_count = attempt_count + ?, resolution_code = ?, observed_pin_json = ?,
                    last_error = ?, updated_at = ?
                WHERE clear_id = ? AND status = 'pending' RETURNING status
                """,
                (
                    status, MAX_OUTBOX_ATTEMPTS, status, int(status == "pending"), resolution_code,
                    observed_pin_json, detail if status == "pending" else None, _now(), clear_id,
                ),
            ).fetchone()
            if row is None:
                raise OutboxCorruptionError(f"Pending clear {clear_id} disappeared")
            if audit_event is not None:
                self._write_audit_event(conn, audit_event)
            return row["status"]

    def update_requeue_status(
        self,
        requeue_id: str,
        *,
        status: str,
        error: str | None = None,
    ) -> str:
        with self.write() as conn:
            row = conn.execute(
                """
                UPDATE pending_watcher_requeues SET
                    status = CASE WHEN ? = 'pending' AND attempt_count + 1 >= ?
                                  THEN 'failed' ELSE ? END,
                    attempt_count = attempt_count + ?, last_error = ?, updated_at = ?
                WHERE requeue_id = ? AND status = 'pending' RETURNING status
                """,
                (
                    status, MAX_OUTBOX_ATTEMPTS, status, int(status == "pending"),
                    error, _now(), requeue_id,
                ),
            ).fetchone()
            if row is None:
                raise OutboxCorruptionError(f"Pending requeue {requeue_id} disappeared")
            return row["status"]

    def list_outbox_failures(self) -> list[dict[str, object]]:
        with self.read() as conn:
            return [
                dict(row) for row in conn.execute(
                    """
                    SELECT clear_id AS item_id, 'pin_clear' AS item_type,
                           tombstone_id, attempt_count, last_error, updated_at
                    FROM pending_pin_clears WHERE status = 'failed'
                    UNION ALL
                    SELECT requeue_id, 'watcher_requeue', tombstone_id,
                           attempt_count, last_error, updated_at
                    FROM pending_watcher_requeues WHERE status = 'failed'
                    ORDER BY updated_at, item_id
                    """
                )
            ]

    def retry_failed_outbox_items(self) -> tuple[int, int]:
        with self.write() as conn:
            now = _now()
            pin_count = conn.execute(
                """
                UPDATE pending_pin_clears SET status = 'pending', attempt_count = 0,
                    last_error = NULL, resolution_code = NULL, updated_at = ?
                WHERE status = 'failed'
                """,
                (now,),
            ).rowcount
            requeue_count = conn.execute(
                """
                UPDATE pending_watcher_requeues SET status = 'pending', attempt_count = 0,
                    last_error = NULL, updated_at = ?
                WHERE status = 'failed'
                """,
                (now,),
            ).rowcount
            return pin_count, requeue_count


def create_audit_event(
    tombstone_id: str,
    run_id: str,
    event_type: AuditEventType,
    detail: str,
    *,
    recovery_mode: Stage1RecoveryMode | None = None,
) -> TombstoneAuditEvent:
    return TombstoneAuditEvent(
        event_id=str(uuid4()), tombstone_id=tombstone_id, run_id=run_id,
        event_type=event_type, detail=detail, recovery_mode=recovery_mode, created_at=_now(),
    )
