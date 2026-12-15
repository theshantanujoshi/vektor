"""Offline track names from local GBX headers, keyed by exact Trackmania UID."""

from __future__ import annotations

import ctypes
import os
import re
import sys
import threading
import time
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

from vektor.adapters.trackmania.public_refs import inspect_gbx_header


def clean_map_name(name: str | None, uid: str) -> str | None:
    clean = re.sub(r"\$[0-9a-fA-F]{3}|\$[a-zA-Z<>]", "", name or "").strip()
    return clean if clean and clean != uid and clean != "Trackmania map" else None


def map_display_name(name: str | None, uid: str) -> str:
    clean = clean_map_name(name, uid)
    if clean:
        return clean
    if not uid:
        return "Trackmania map"
    code = 2166136261
    for char in uid:
        code = ((code ^ ord(char)) * 16777619) & 0xFFFFFFFF
    return f"Unnamed track · {code:08X}"


def default_map_name_roots() -> tuple[Path, ...]:
    documents = Path.home() / "Documents"
    if sys.platform == "win32":
        # The Documents known folder can point into OneDrive or another volume.
        buffer = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buffer) == 0:
            documents = Path(buffer.value)
    game = documents / "Trackmania"
    roots = [game / "Replays", game / "Maps"]
    if sys.platform == "win32":
        roots.append(Path(os.environ.get("PROGRAMDATA", "C:/ProgramData")) / "Trackmania/Cache")
    return tuple(roots)


class LocalMapNames:
    """Bounded metadata reads on cache misses, never reading telemetry or contacting a service."""

    def __init__(self, roots: Iterable[Path] | None = None) -> None:
        self.roots = tuple(roots) if roots is not None else default_map_name_roots()
        self._names: dict[str, str] = {}
        self._refresh_after = 0.0
        self._lock = threading.Lock()

    def resolve(self, uid: str, name: str | None = None) -> str | None:
        provided = clean_map_name(name, uid)
        if provided or not uid:
            return provided
        with self._lock:
            if uid in self._names:
                return self._names[uid]
            if time.monotonic() >= self._refresh_after:
                self._refresh_after = time.monotonic() + 30.0
                self._scan_headers()
            return self._names.get(uid)

    def _scan_headers(self) -> None:
        remaining = 256
        for root in self.roots:
            try:
                for path in root.rglob("*"):
                    if path.suffix.lower() != ".gbx" or not path.is_file():
                        continue
                    if remaining <= 0:
                        return
                    remaining -= 1
                    try:
                        # Skip cloud placeholders so resolving a name stays offline.
                        attributes = getattr(path.stat(), "st_file_attributes", 0)
                        if attributes & (0x1000 | 0x40000 | 0x400000):
                            continue
                        header = inspect_gbx_header(path, header_only=True)
                        uid = header.map_uid
                        name = clean_map_name(header.map_name, uid or "")
                        if uid and name:
                            self._names[uid] = name
                    except (OSError, ValueError):
                        continue
            except OSError:
                continue


@lru_cache(maxsize=1)
def local_map_names() -> LocalMapNames:
    return LocalMapNames()
