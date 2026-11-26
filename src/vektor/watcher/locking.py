"""Single-writer advisory OS lockfile (~/.vektor/watcher.lock) across ui & watch processes."""

from __future__ import annotations

import json
import os
import sys
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO

_LOCK_BYTE_OFFSET = 4096
_METADATA_MAX_BYTES = 4000

_IN_PROCESS_GUARD = threading.Lock()
_IN_PROCESS_OWNED: set[str] = set()


@dataclass(frozen=True)
class WatcherLockOwner:
    """Owner metadata stored inside watcher.lock."""

    pid: int
    mode: str
    started_at: str


def _lock_range(fh: IO[bytes]) -> None:
    fh.seek(_LOCK_BYTE_OFFSET)
    if sys.platform == "win32":
        import msvcrt

        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
    else:  # pragma: no cover - POSIX branch
        import fcntl

        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_range(fh: IO[bytes]) -> None:
    fh.seek(_LOCK_BYTE_OFFSET)
    if sys.platform == "win32":
        import msvcrt

        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    else:  # pragma: no cover - POSIX branch
        import fcntl

        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


class WatcherLock:
    """Non-blocking OS advisory lock preventing overlapping watcher writers on VEKTOR_HOME."""

    def __init__(self, lock_path: Path, *, mode: str = "embedded") -> None:
        self.lock_path = Path(lock_path).expanduser().resolve()
        self.mode = mode
        self._fh: IO[bytes] | None = None
        self._key = str(self.lock_path).lower()

    @property
    def acquired(self) -> bool:
        return self._fh is not None

    def acquire(self) -> bool:
        """Attempt non-blocking exclusive lock; returns False if another watcher owns it."""
        if self._fh is not None:
            return True

        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        with _IN_PROCESS_GUARD:
            if self._key in _IN_PROCESS_OWNED:
                return False

            flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0)
            fd = os.open(self.lock_path, flags, 0o666)
            fh = os.fdopen(fd, "r+b", buffering=0)
            try:
                fh.seek(0, os.SEEK_END)
                if fh.tell() <= _LOCK_BYTE_OFFSET:
                    fh.seek(_LOCK_BYTE_OFFSET)
                    fh.write(b"\x00")
                    fh.flush()
                _lock_range(fh)
            except OSError:
                fh.close()
                return False

            meta = {
                "pid": os.getpid(),
                "mode": self.mode,
                "started_at": datetime.now(UTC).isoformat(),
            }
            payload = (json.dumps(meta) + "\n").encode("utf-8")[:_METADATA_MAX_BYTES]
            fh.seek(0)
            fh.write(payload.ljust(_METADATA_MAX_BYTES, b" "))
            fh.flush()
            self._fh = fh
            _IN_PROCESS_OWNED.add(self._key)
            return True

    def release(self) -> None:
        """Release advisory lock cleanly if held by this instance."""
        if self._fh is None:
            return
        with _IN_PROCESS_GUARD:
            try:
                self._fh.seek(0)
                self._fh.write(b" " * _METADATA_MAX_BYTES)
                self._fh.flush()
                _unlock_range(self._fh)
            except OSError:
                pass
            finally:
                try:
                    self._fh.close()
                finally:
                    self._fh = None
                    _IN_PROCESS_OWNED.discard(self._key)

    @classmethod
    def inspect_owner(cls, lock_path: Path) -> WatcherLockOwner | None:
        """Return live lock owner metadata ONLY if an external/in-process lock is active."""
        resolved = Path(lock_path).expanduser().resolve()
        if not resolved.exists():
            return None

        key = str(resolved).lower()
        with _IN_PROCESS_GUARD:
            in_proc = key in _IN_PROCESS_OWNED

        if not in_proc:
            # Probe non-destructively at the lock offset; if we CAN lock it, no live owner holds it.
            probe = cls(resolved, mode="probe")
            if probe.acquire():
                probe.release()
                return None

        try:
            # Unbuffered read stops before byte 4096 so Windows range lock does not trigger EACCES.
            with resolved.open("rb", buffering=0) as fh:
                raw = fh.read(_METADATA_MAX_BYTES).decode("utf-8", errors="ignore").strip()
            if not raw:
                return None
            data = json.loads(raw)
            return WatcherLockOwner(
                pid=int(data["pid"]),
                mode=str(data.get("mode", "unknown")),
                started_at=str(data.get("started_at", "")),
            )
        except (OSError, ValueError, KeyError, json.JSONDecodeError):
            return None

    def __enter__(self) -> WatcherLock:
        self.acquire()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.release()
