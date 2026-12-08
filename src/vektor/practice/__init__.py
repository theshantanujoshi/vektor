"""Practice lifecycle package: sessions, fingerprinting, tombstones, and curation."""

from importlib import import_module
from typing import TYPE_CHECKING

from vektor.practice.fingerprint import (
    DeletedRunTombstoneError,
    compute_canonical_telemetry_sha256,
    compute_file_raw_sha256,
)
from vektor.practice.tombstones import (
    RunLifecycleEligibilityError,
    RunPendingDeletionError,
    TombstoneMatch,
    TombstoneReadinessError,
    assert_runs_not_deleting,
    check_ingestion_tombstone,
    delete_execution_lock,
    ensure_lifecycle_guard_schema,
    ensure_tombstones_schema,
    lifecycle_operation_lock,
    list_excluded_run_ids,
    list_pending_delete_run_ids,
)

if TYPE_CHECKING:
    from vektor.practice.db import PracticeStore as PracticeStore
    from vektor.practice.models import PracticeSchemaCorruptError as PracticeSchemaCorruptError
    from vektor.practice.models import PracticeSchemaVersionError as PracticeSchemaVersionError
    from vektor.practice.service import PracticeService as PracticeService


_LAZY_MODULE_EXPORTS = {
    "cohorts": {
        "CohortEligibilityError", "CohortSummary", "CohortVerificationOutcome",
        "HypothesisCohortRecord",
    },
    "db": {"PracticeStore"},
    "deletion_models": {
        "AnomalousDeleteResolutionReport", "CancelDeleteReport", "DeleteRunOutcome",
        "DeletionCancellingError", "DeletionIrreversibleError", "OutboxCorruptionError",
        "OutboxRetryReport", "ReconcileReport", "RestoreTombstoneReport", "TombstoneNotFoundError",
        "TombstoneRecord", "UnsafeSourcePathError", "WatcherReceiptConflictError",
    },
    "models": {
        "CurationRecord", "PracticeSchemaCorruptError", "PracticeSchemaVersionError",
        "PracticeSessionRecord", "ProgressionReport", "SessionConflictError",
        "SessionNotFoundError",
    },
    "pins": {
        "LocalOverlayPinSnapshotReader", "PinClearConfigurationError", "PinGenerationProvider",
        "Stage0PinIdentity", "SynchronizedOverlayPinClearExecutor",
    },
    "service": {"PracticeService"},
}
_LAZY_EXPORTS = {
    name: module for module, names in _LAZY_MODULE_EXPORTS.items() for name in names
}


def __getattr__(name: str) -> object:
    # The practice service depends on storage, watcher, and overlay, which already use
    # this package's Slice 1 primitives during their own module initialization.
    module = _LAZY_EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(import_module(f".{module}", __name__), name)


__all__ = [
    "DeletedRunTombstoneError",
    "RunLifecycleEligibilityError",
    "RunPendingDeletionError",
    "TombstoneMatch",
    "TombstoneReadinessError",
    "assert_runs_not_deleting",
    "check_ingestion_tombstone",
    "compute_canonical_telemetry_sha256",
    "compute_file_raw_sha256",
    "delete_execution_lock",
    "ensure_lifecycle_guard_schema",
    "ensure_tombstones_schema",
    "lifecycle_operation_lock",
    "list_excluded_run_ids",
    "list_pending_delete_run_ids",
    *sorted(_LAZY_EXPORTS),
]
