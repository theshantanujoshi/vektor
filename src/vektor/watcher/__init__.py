"""M2-B operational folder watcher, file readiness gate, and receipt storage."""

from typing import TYPE_CHECKING

from vektor.watcher.db import (
    AnalysisStatus,
    IngestReceiptRecord,
    ReceiptStatus,
    WatchedSourceRecord,
    WatcherRuntimeState,
    WatcherStore,
    WatchRole,
    configure_wal_sqlite,
    default_openplanet_runs_dir,
)
from vektor.watcher.locking import WatcherLock, WatcherLockOwner

if TYPE_CHECKING:
    from vektor.watcher.service import TelemetryWatcherService as TelemetryWatcherService


def __getattr__(name: str) -> object:
    if name == "TelemetryWatcherService":
        from vektor.watcher.service import TelemetryWatcherService

        return TelemetryWatcherService
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "AnalysisStatus",
    "IngestReceiptRecord",
    "ReceiptStatus",
    "TelemetryWatcherService",
    "WatchRole",
    "WatchedSourceRecord",
    "WatcherLock",
    "WatcherLockOwner",
    "WatcherRuntimeState",
    "WatcherStore",
    "configure_wal_sqlite",
    "default_openplanet_runs_dir",
]
