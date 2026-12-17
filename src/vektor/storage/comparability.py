"""Case-sensitive comparability readiness and explicit offline library migration.

Opening a store never rewrites existing scope keys. Legacy grouped operations fail
closed with the command needed to create a migrated copy; raw run history remains
readable. Finalized tombstones without source context require an explicit mapping.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from vektor.core.schema import RunContext
from vektor.practice.tombstones import TombstoneReadinessError, lifecycle_operation_lock


class ComparabilityMigrationRequiredError(TombstoneReadinessError):
    """Legacy scope keys require a reviewed offline copy migration."""


def legacy_comparability_key(context: RunContext) -> str:
    return context.model_copy(
        update={"map_or_seed": context.map_or_seed.lower()}
    ).comparability_key()


def _read_rows(base_dir: Path):
    path = base_dir / "vektor.db"
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        return conn.execute("SELECT run_id, comparability_key, context_json FROM runs").fetchall()


def assert_comparability_ready(base_dir: Path) -> None:
    """Fence live joins until persisted source scopes agree with exact-case contexts."""
    base_dir = Path(base_dir).resolve()
    with lifecycle_operation_lock(base_dir):
        if (base_dir / ".comparability-migration-in-progress").exists():
            raise ComparabilityMigrationRequiredError("Comparability migration is incomplete")
        if not (base_dir / "vektor.db").is_file():
            return
        rows = _read_rows(base_dir)
        contexts = [RunContext.model_validate_json(raw) for _, _, raw in rows]
        mismatched = [
            rid
            for rid, key, raw in rows
            if key != RunContext.model_validate_json(raw).comparability_key()
        ]
        current = {ctx.comparability_key() for ctx in contexts}
        aliases = {
            legacy_comparability_key(ctx)
            for ctx in contexts
            if legacy_comparability_key(ctx) != ctx.comparability_key()
        }
        version = _version(base_dir)
        legacy_metadata = bool(aliases) and version != 2
        stale_derived = False
        unresolved_history = False
        if not mismatched and (aliases - current or version != 2):
            try:
                keys = library_scope_keys(base_dir)
                stale_derived = bool(keys & (aliases - current))
                unresolved_history = version != 2 and bool(keys - current)
            except sqlite3.Error as exc:
                raise TombstoneReadinessError(
                    f"Cannot validate comparability scopes: {exc}"
                ) from exc
        if mismatched or legacy_metadata or stale_derived or unresolved_history:
            raise ComparabilityMigrationRequiredError(
                "Comparability migration required for legacy or inconsistent scope keys. "
                "Create a separate migrated library with: python -m vektor.storage.comparability "
                f'"{base_dir}" "<new-library-directory>". Source library stays unchanged. '
                f"Affected runs: {', '.join(mismatched[:5])}"
            )


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _tables(conn: sqlite3.Connection):
    return [
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    ]


def _scope_keys(path: Path) -> set[str]:
    keys = set()
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        for table in _tables(conn):
            for column in conn.execute(f"PRAGMA table_info({_quoted(table)})"):
                name = column[1]
                if name.endswith("comparability_key"):
                    keys.update(
                        row[0]
                        for row in conn.execute(
                            f"SELECT DISTINCT {_quoted(name)} FROM {_quoted(table)}"
                        )
                        if row[0]
                    )
                elif name.endswith("_json"):
                    for (raw,) in conn.execute(f"SELECT {_quoted(name)} FROM {_quoted(table)}"):
                        if isinstance(raw, str):
                            try:
                                keys.update(_json_scope_keys(json.loads(raw)))
                            except ValueError:
                                continue
    return keys


def _json_scope_keys(value) -> set[str]:
    keys = set()
    if isinstance(value, dict):
        for name, item in value.items():
            if name.endswith("comparability_key") and isinstance(item, str) and item:
                keys.add(item)
            else:
                keys.update(_json_scope_keys(item))
    elif isinstance(value, list):
        for item in value:
            keys.update(_json_scope_keys(item))
    return keys


def library_scope_keys(base_dir: Path) -> set[str]:
    """Inspect scalar and nested scopes, including pins and payload-only history."""
    keys = set().union(*(_scope_keys(path) for path in base_dir.glob("*.db")))
    for path in base_dir.glob("*.json"):
        try:
            keys.update(_json_scope_keys(json.loads(path.read_text(encoding="utf-8"))))
        except (ValueError, UnicodeError):
            continue
    return keys


def _version(base_dir: Path) -> int | None:
    with closing(sqlite3.connect((base_dir / "vektor.db").as_uri() + "?mode=ro", uri=True)) as conn:
        if "storage_meta" not in _tables(conn):
            return None
        row = conn.execute(
            "SELECT value FROM storage_meta WHERE key='comparability_version'"
        ).fetchone()
        return int(row[0]) if row else None


def _rewrite_json(value, mapping):
    if isinstance(value, dict):
        return {
            key: mapping.get(item, item)
            if key.endswith("comparability_key") and isinstance(item, str)
            else _rewrite_json(item, mapping)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_rewrite_json(item, mapping) for item in value]
    return value


def _rewrite_database(path: Path, mapping: dict[str, str], source: Path, destination: Path) -> None:
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("PRAGMA journal_mode=DELETE")
        if path.name == "vektor.db" and "track_snapshots" in _tables(conn):
            run_ids = [row[0] for row in conn.execute("SELECT run_id FROM runs")]
            for snap_id, old_key, raw in conn.execute(
                "SELECT snapshot_id, comparability_key, payload_json FROM track_snapshots"
            ).fetchall():
                payload = json.loads(raw)
                if "owner_run_id" not in payload:
                    owners = [rid for rid in run_ids if snap_id == f"snap_{rid}_{old_key}"]
                    if len(owners) == 1:
                        payload["owner_run_id"] = owners[0]
                        conn.execute(
                            "UPDATE track_snapshots SET payload_json=? WHERE snapshot_id=?",
                            (json.dumps(payload), snap_id),
                        )
        for table in _tables(conn):
            columns = [row[1] for row in conn.execute(f"PRAGMA table_info({_quoted(table)})")]
            for column in columns:
                if column.endswith("comparability_key"):
                    # Map each original value once; chained mappings must not cascade.
                    for rowid, old in conn.execute(
                        f"SELECT rowid,{_quoted(column)} FROM {_quoted(table)}"
                    ).fetchall():
                        new = mapping.get(old, old)
                        if old != new:
                            conn.execute(
                                f"UPDATE {_quoted(table)} SET {_quoted(column)}=? WHERE rowid=?",
                                (new, rowid),
                            )
                elif column.endswith("_json"):
                    for rowid, raw in conn.execute(
                        f"SELECT rowid,{_quoted(column)} FROM {_quoted(table)}"
                    ).fetchall():
                        if not isinstance(raw, str):
                            continue
                        try:
                            value = json.loads(raw)
                        except ValueError:
                            continue
                        updated = _rewrite_json(value, mapping)
                        if updated != value:
                            conn.execute(
                                f"UPDATE {_quoted(table)} SET {_quoted(column)}=? WHERE rowid=?",
                                (json.dumps(updated, separators=(",", ":")), rowid),
                            )
                elif column in {"obs_npz_path", "artifact_path"}:
                    for rowid, raw in conn.execute(
                        f"SELECT rowid,{_quoted(column)} FROM {_quoted(table)}"
                    ).fetchall():
                        if raw and Path(raw).is_absolute() and Path(raw).is_relative_to(source):
                            new_path = destination / Path(raw).relative_to(source)
                            conn.execute(
                                f"UPDATE {_quoted(table)} SET {_quoted(column)}=? WHERE rowid=?",
                                (str(new_path), rowid),
                            )
        if path.name == "vektor.db":
            conn.execute(
                "CREATE TABLE IF NOT EXISTS storage_meta (key TEXT PRIMARY KEY,value TEXT NOT NULL)"
            )
            conn.execute("INSERT OR REPLACE INTO storage_meta VALUES ('comparability_version','2')")
        if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError(f"Migration integrity check failed: {path.name}")


def _validate_archive_copy(staging: Path, destination: Path) -> None:
    from zipfile import BadZipFile, ZipFile

    from vektor.storage.store import is_owned_observation_path

    with closing(sqlite3.connect(staging / "vektor.db")) as conn:
        for run_id, raw in conn.execute("SELECT run_id, obs_npz_path FROM runs"):
            target = Path(raw)
            actual = staging / "observations" / target.name
            if (
                target.parent != destination / "observations"
                or not is_owned_observation_path(staging / "observations", run_id, actual)
                or not actual.is_file()
            ):
                raise ValueError(f"Migration contains an unowned or missing archive: {raw}")
            try:
                with ZipFile(actual) as archive:
                    if archive.testzip() is not None:
                        raise ValueError(f"Corrupt observation archive: {actual.name}")
            except BadZipFile as exc:
                raise ValueError(f"Corrupt observation archive: {actual.name}") from exc


def migrate_library_copy(
    source_dir: Path, destination_dir: Path, *, key_mapping: dict[str, str] | None = None
) -> Path:
    """Publish a complete migrated copy only after every database succeeds.

    Stop services before invoking this offline operation. The source and the SQLite
    backups inside the result retain original records. Case-colliding legacy groups
    require splitting/rebuilding analyses rather than assigning one replacement key.
    """
    import os
    import shutil
    import stat
    from uuid import uuid4

    source = Path(source_dir).resolve()
    destination = Path(destination_dir).resolve()
    if (
        destination.exists()
        or destination.is_relative_to(source)
        or source.is_relative_to(destination)
    ):
        raise ValueError("Destination must be a new separate library directory")
    if not (source / "vektor.db").is_file():
        raise ValueError("Source must contain vektor.db")
    staging = destination.parent / f".{destination.name}.migration-{uuid4().hex}"
    with lifecycle_operation_lock(source):
        if (source / ".comparability-migration-in-progress").exists():
            raise ComparabilityMigrationRequiredError(
                "Source comparability migration is incomplete"
            )
        for directory, dirs, files in os.walk(source, followlinks=False):
            for name in (*dirs, *files):
                path = Path(directory) / name
                info = path.lstat()
                if path.is_symlink() or getattr(info, "st_file_attributes", 0) & getattr(
                    stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
                ):
                    raise ValueError(f"Migration source contains a link or reparse point: {path}")
        rows = _read_rows(source)
        contexts = [(key, RunContext.model_validate_json(raw)) for _, key, raw in rows]
        current = {ctx.comparability_key() for _, ctx in contexts}
        needs_legacy = _version(source) != 2 or any(
            key != ctx.comparability_key() for key, ctx in contexts
        )
        buckets = {}
        for key, context in contexts:
            old = legacy_comparability_key(context)
            if needs_legacy or old not in current:
                buckets.setdefault(old, set()).add(context.comparability_key())
            buckets.setdefault(key, set()).add(context.comparability_key())
        ambiguous = {key: sorted(values) for key, values in buckets.items() if len(values) > 1}
        if ambiguous:
            raise ComparabilityMigrationRequiredError(
                f"Ambiguous legacy case-collision buckets: {json.dumps(ambiguous)}. "
                "Separate the exact-case map groups and rebuild their analyses; "
                "a global mapping is unsafe."
            )
        mapping = {key: next(iter(values)) for key, values in buckets.items()}
        for old, new in (key_mapping or {}).items():
            if old in mapping and mapping[old] != new:
                raise ComparabilityMigrationRequiredError(
                    f"Operator mapping conflicts with known context for {old}"
                )
            mapping[old] = new
        databases = sorted(source.glob("*.db"))
        keys = library_scope_keys(source)
        unresolved = keys - set(mapping) - current
        if unresolved:
            raise ComparabilityMigrationRequiredError(
                "Missing reviewed key mapping for context-free history/tombstones: "
                f"{sorted(unresolved)}. "
                "Supply --key-mapping mapping.json with explicit old-key to exact new-key entries."
            )
        practice = source / "practice.db"
        if practice.is_file():
            with closing(sqlite3.connect(practice.as_uri() + "?mode=ro", uri=True)) as conn:
                tables = _tables(conn)
                if (
                    "hypothesis_cohorts" in tables
                    and conn.execute(
                        "SELECT 1 FROM hypothesis_cohorts WHERE status_sync != 'in_sync' LIMIT 1"
                    ).fetchone()
                ):
                    raise ComparabilityMigrationRequiredError(
                        "Reconcile unresolved hypothesis cohort sync states "
                        "before offline migration"
                    )
                for table in ("pending_deletes", "pending_pin_clears", "pending_watcher_requeues"):
                    if table not in tables:
                        continue
                    predicate = (
                        ""
                        if table == "pending_deletes"
                        else " WHERE status IN ('pending','failed')"
                    )
                    if conn.execute(
                        f"SELECT 1 FROM {_quoted(table)}{predicate} LIMIT 1"
                    ).fetchone():
                        raise ComparabilityMigrationRequiredError(
                            "Complete pending deletion/pin/requeue operations "
                            "before offline migration"
                        )
        destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copytree(
                source,
                staging,
                ignore=shutil.ignore_patterns(
                    "*.db", "*.db-wal", "*.db-shm", "*.lock", ".comparability-backup"
                ),
            )
            marker = staging / ".comparability-migration-in-progress"
            marker.write_text(
                "All databases, JSON scopes, and owned paths must complete", encoding="utf-8"
            )
            backup = staging / ".comparability-backup"
            backup.mkdir()
            for path in databases:
                with (
                    closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as src,
                    closing(sqlite3.connect(staging / path.name)) as out,
                ):
                    src.backup(out)
                shutil.copy2(staging / path.name, backup / path.name)
                _rewrite_database(staging / path.name, mapping, source, destination)
            for path in staging.glob("*.json"):
                try:
                    value = json.loads(path.read_text(encoding="utf-8"))
                except (ValueError, UnicodeError):
                    continue
                updated = _rewrite_json(value, mapping)
                if updated != value:
                    path.write_text(json.dumps(updated, indent=2), encoding="utf-8")
            (staging / "comparability-migration.json").write_text(
                json.dumps({"version": 2, "source": str(source), "mapping": mapping}, indent=2),
                encoding="utf-8",
            )
            _validate_archive_copy(staging, destination)
            marker.unlink()
            assert_comparability_ready(staging)
            staging.rename(destination)
        except BaseException:
            if (
                staging.parent == destination.parent
                and staging.name.startswith(f".{destination.name}.migration-")
                and staging.exists()
            ):
                shutil.rmtree(staging)
            raise
    return destination


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(
        description="Create a case-sensitive migrated copy of an offline Vektor library"
    )
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--key-mapping", type=Path)
    args = parser.parse_args()
    mapping = json.loads(args.key_mapping.read_text()) if args.key_mapping else None
    try:
        result = migrate_library_copy(args.source, args.destination, key_mapping=mapping)
    except (ValueError, TombstoneReadinessError) as exc:
        parser.exit(2, f"{exc}\n")
    print(result)


if __name__ == "__main__":
    main()
