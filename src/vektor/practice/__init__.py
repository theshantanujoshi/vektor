"""Practice lifecycle package: fingerprinting, tombstones, locking, and curation."""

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
]
