"""Lightweight capture signal for services that do not depend on ML workers."""

import sqlite3
from contextlib import closing
from pathlib import Path


def is_library_capture_active(base_dir: Path) -> bool:
    """Inspect registered roots; unknown/unreadable signals defer heavy work."""
    from vektor.storage.store import default_data_dir
    from vektor.watcher.db import default_openplanet_runs_dir

    home = Path(base_dir).resolve()
    try:
        if (home / "capture.active").exists():
            return True
        roots = [home / "captures"]
        if home == default_data_dir().resolve():
            roots.append(default_openplanet_runs_dir())
        database = home / "watcher.db"
        if database.is_file():
            with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as conn:
                roots.extend(
                    Path(row[0])
                    for row in conn.execute("SELECT root_path FROM watch_sources WHERE enabled=1")
                )
        return any(next(root.rglob("*.part"), None) is not None for root in roots if root.exists())
    except (OSError, sqlite3.Error, RuntimeError):
        return True
