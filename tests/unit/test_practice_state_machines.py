"""Persistence and concurrency checks for the practice lifecycle."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

import vektor.practice as practice
from vektor.practice.tombstones import ensure_lifecycle_guard_schema, ensure_tombstones_schema


def test_bootstrap_publishes_complete_v2_schema(tmp_path: Path) -> None:
    path = tmp_path / "practice.db"
    store = practice.PracticeStore(path)

    assert store.get_schema_version() == 2
    with closing(sqlite3.connect(path)) as conn:
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert len(tables) == 15
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.parametrize("version", [0, 1])
def test_migration_preserves_slice_one_curations(tmp_path: Path, version: int) -> None:
    path = tmp_path / "practice.db"
    with closing(sqlite3.connect(path)) as conn, conn:
        ensure_tombstones_schema(conn)
        ensure_lifecycle_guard_schema(conn)
        conn.execute(
            "INSERT INTO run_curations VALUES ('old-run', 'excluded', 'reason', NULL, 'a', 'b')"
        )
        if version == 1:
            conn.execute("PRAGMA user_version = 1")
            conn.execute(
                "CREATE TABLE practice_meta (key TEXT PRIMARY KEY, value_json TEXT NOT NULL, "
                "updated_at TEXT NOT NULL)"
            )
            conn.execute("INSERT INTO practice_meta VALUES ('schema_version', '1', 'a')")

    store = practice.PracticeStore(path)

    assert store.get_schema_version() == 2
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT * FROM run_curations").fetchone() == (
            "old-run", "excluded", "reason", None, "a", "b"
        )


def test_non_regular_database_is_rejected_without_replacement(tmp_path: Path) -> None:
    path = tmp_path / "practice.db"
    path.mkdir()

    with pytest.raises(practice.PracticeSchemaCorruptError):
        practice.PracticeStore(path)

    assert path.is_dir()


@pytest.mark.parametrize(
    ("user_version", "metadata_version", "guards", "partial", "expected"),
    [
        (3, None, True, False, "PracticeSchemaVersionError"),
        (1, "3", True, False, "PracticeSchemaVersionError"),
        (1, "true", True, False, "PracticeSchemaCorruptError"),
        (0, "1", True, False, "PracticeSchemaCorruptError"),
        (2, None, True, False, "PracticeSchemaCorruptError"),
        (2, "2", True, False, "PracticeSchemaCorruptError"),
        (0, None, False, False, "TombstoneReadinessError"),
        (0, None, True, True, "PracticeSchemaCorruptError"),
    ],
)
def test_version_matrix_leaves_invalid_database_untouched(
    tmp_path: Path,
    user_version: int,
    metadata_version: str | None,
    guards: bool,
    partial: bool,
    expected: str,
) -> None:
    path = tmp_path / "practice.db"
    with closing(sqlite3.connect(path)) as conn, conn:
        if guards:
            ensure_tombstones_schema(conn)
            ensure_lifecycle_guard_schema(conn)
        if partial:
            conn.execute("CREATE TABLE practice_sessions (session_id TEXT PRIMARY KEY)")
        if metadata_version is not None:
            conn.execute("CREATE TABLE practice_meta (key TEXT PRIMARY KEY, value_json TEXT)")
            conn.execute(
                "INSERT INTO practice_meta VALUES ('schema_version', ?)", (metadata_version,),
            )
        conn.execute(f"PRAGMA user_version = {user_version}")
    before = path.read_bytes()

    with pytest.raises(getattr(practice, expected)):
        practice.PracticeStore(path)

    assert path.read_bytes() == before
