"""Durable deletion snapshots and operator-facing lifecycle reports."""

from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from vektor.practice.pins import Stage0PinIdentity
from vektor.practice.tombstones import RunPendingDeletionError
from vektor.watcher.db import PriorWatcherReceiptState, Stage1ReceiptMarker

PendingDeleteStage = Literal[
    "recorded", "watcher_tombstoning", "watcher_tombstoned", "stage1_conflict",
    "citation_conflict", "core_deleted", "source_unlinked", "cancelling",
    "reconcile_failed", "finalized",
]
Stage1RecoveryMode = Literal[
    "normal_step1b", "post_step1b_invariant_only", "skipped_no_targets",
]
PinIntentReason = Literal[
    "cascade_hypothesis_deleted", "last_run_in_comparability_deleted",
    "cascade_and_empty_comparability",
]
PinClearOutcomeStatus = Literal[
    "not_needed", "pending", "applied", "superseded", "deferred_unverified", "failed",
]
RequeueStatus = Literal["not_requested", "pending", "applied", "source_missing", "failed"]
WatcherRollbackStatus = Literal[
    "not_applicable", "restored_all", "skipped_not_modified", "conflict_preserved",
]
ConflictPhase = Literal["stage1_precheck", "stage1_recovery", "cancel_restore"]
AuditEventType = Literal[
    "stage1_invariant_recovery", "stage1_conflict_detected", "cancel_conflict_preserved",
    "anomalous_delete_flagged", "anomalous_delete_resolved", "pin_clear_superseded",
    "pin_clear_deferred_unverified",
]


class TombstoneNotFoundError(KeyError):
    """There is no tombstone for the requested operation."""


class DeletionIrreversibleError(RuntimeError):
    """The canonical run has already been removed."""


class DeletionCancellingError(RunPendingDeletionError):
    """A forward delete was requested during cancellation."""


class WatcherReceiptConflictError(RuntimeError):
    """A watcher receipt changed during deletion."""


class UnsafeSourcePathError(ValueError):
    """The path is outside the verified cleanup boundary."""


class OutboxCorruptionError(RuntimeError):
    """The persisted snapshot or checkpoint cannot be used safely."""


class _FrozenRecord(BaseModel):
    model_config = ConfigDict(frozen=True)


class _PinIntentFields(_FrozenRecord):
    map_uid: str
    comparability_key: str
    target_hypothesis_ids: tuple[str, ...] = ()
    clear_if_empty_comp: bool = False
    reason: PinIntentReason


class PlannedPinClearIntent(_PinIntentFields):
    stage0_pin_identity: Stage0PinIdentity


class _SnapshotFields(_FrozenRecord):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    operation_nonce: str
    run_id: str
    comparability_key: str
    map_or_seed: str
    player_id: str
    is_reference: bool
    force_delete: bool
    delete_source_file: bool
    reason: str
    obs_npz_path: str | None
    telemetry_sha256: str | None
    raw_file_sha256: str | None
    source_paths: tuple[str, ...] = ()
    prior_watcher_receipts: tuple[PriorWatcherReceiptState, ...] = ()
    prior_curation_exists: bool = False
    prior_curation_status: Literal["active", "excluded", "deleting"] | None = None
    prior_curation_reason: str | None = None
    prior_curation_notes: str | None = None
    prior_curation_created_at: str | None = None
    prior_curation_updated_at: str | None = None
    prior_session_id: str | None = None
    prior_session_assigned_by: str | None = None
    prior_session_assigned_at: str | None = None
    candidate_cascaded_hypothesis_ids: tuple[str, ...] = ()
    candidate_invalidated_hypothesis_ids: tuple[str, ...] = ()
    affected_attribution_ids: tuple[str, ...] = ()
    affected_snapshot_ids: tuple[str, ...] = ()
    will_empty_comparability_group: bool = False


class PreDeleteSnapshot(_SnapshotFields):
    snapshot_version: Literal[2] = 2
    planned_pin_clear: PlannedPinClearIntent | None = None
    # A new citation can appear after Stage 0 even when no clear was planned.
    stage0_pin_identity: Stage0PinIdentity | None = None


class _LegacyPreDeleteSnapshotV1(_SnapshotFields):
    snapshot_version: Literal[1]
    planned_pin_clear: _PinIntentFields | None = None


def plan_pin_clear(
    map_uid: str,
    comparability_key: str,
    hypotheses: tuple[str, ...],
    empty_group: bool,
    identity: Stage0PinIdentity,
) -> PlannedPinClearIntent | None:
    if not hypotheses and not empty_group:
        return None
    if hypotheses and empty_group:
        reason: PinIntentReason = "cascade_and_empty_comparability"
    elif hypotheses:
        reason = "cascade_hypothesis_deleted"
    else:
        reason = "last_run_in_comparability_deleted"
    return PlannedPinClearIntent(
        map_uid=map_uid, comparability_key=comparability_key, target_hypothesis_ids=hypotheses,
        clear_if_empty_comp=empty_group, reason=reason, stage0_pin_identity=identity,
    )


def parse_pre_delete_snapshot(raw_json: str, *, prefs_path: str | None = None) -> PreDeleteSnapshot:
    try:
        document = json.loads(raw_json)
        if not isinstance(document, dict) or type(document.get("snapshot_version")) is not int:
            raise ValueError("Snapshot must have an integer version")
        if document["snapshot_version"] == 2:
            return PreDeleteSnapshot.model_validate_json(raw_json)
        if document["snapshot_version"] != 1:
            raise ValueError("Unsupported snapshot version")
        legacy = _LegacyPreDeleteSnapshotV1.model_validate_json(raw_json)
        identity = Stage0PinIdentity(
            identity_mode="unverified", capture_status="unverified", map_uid=legacy.map_or_seed,
            prefs_path=prefs_path, capture_detail="Legacy snapshot has no Stage 0 pin identity",
        )
        if legacy.planned_pin_clear is not None:
            planned = PlannedPinClearIntent(
                **legacy.planned_pin_clear.model_dump(), stage0_pin_identity=identity
            )
        else:
            planned = plan_pin_clear(
                legacy.map_or_seed, legacy.comparability_key,
                legacy.candidate_cascaded_hypothesis_ids, legacy.will_empty_comparability_group,
                identity,
            )
        return PreDeleteSnapshot(
            **legacy.model_dump(exclude={"snapshot_version", "planned_pin_clear"}),
            planned_pin_clear=planned,
        )
    except (ValidationError, ValueError) as exc:
        raise OutboxCorruptionError(f"Invalid pre-delete snapshot: {exc}") from exc


class PendingDeleteRecord(_FrozenRecord):
    run_id: str
    tombstone_id: str
    stage: PendingDeleteStage
    force_delete: bool
    delete_source_file: bool
    pre_delete_snapshot_json: str
    last_error: str | None
    created_at: str
    updated_at: str
    stage1_target_paths: tuple[str, ...]
    stage1_markers: tuple[Stage1ReceiptMarker, ...]
    stage1_watcher_revision: int | None
    stage1_recovery_mode: Stage1RecoveryMode | None
    pre_cancel_stage: PendingDeleteStage | None


class TombstoneRecord(_FrozenRecord):
    tombstone_id: str
    run_id: str
    comparability_key: str
    telemetry_sha256: str | None
    raw_file_sha256: str | None
    source_paths: tuple[str, ...]
    reason: str
    deleted_at: str
    status: Literal["pending", "active", "cancelled", "restored"]
    restored_at: str | None
    restore_reason: str | None
    created_at: str


class TombstoneAuditEvent(_FrozenRecord):
    event_id: str
    tombstone_id: str
    run_id: str
    event_type: AuditEventType
    recovery_mode: Stage1RecoveryMode | None = None
    detail: str
    metadata_json: str = "{}"
    created_at: str


class SourceFileDeletionResult(_FrozenRecord):
    file_path: str
    file_kind: Literal["obs_npz", "source_capture"]
    status: Literal[
        "not_requested", "unlinked", "already_missing", "rejected_unsafe", "failed_transient",
    ]
    detail: str | None = None
    attempt_count: int = 0


class ReceiptRestoreConflict(_FrozenRecord):
    conflict_id: str
    tombstone_id: str
    run_id: str
    source_path: str
    conflict_phase: ConflictPhase
    expected_stage1_revision: int | None = None
    actual_watcher_revision: int | None = None
    expected_stage1_updated_at: str | None = None
    actual_status: str
    actual_last_error: str | None = None
    actual_updated_at: str
    detail: str | None = None
    resolution: Literal["unresolved", "acknowledged", "superseded_by_cancel"] = "unresolved"


class DeleteRunOutcome(_FrozenRecord):
    run_id: str
    tombstone_id: str
    deleted: bool
    already_deleted: bool = False
    stage: PendingDeleteStage
    cascaded_hypothesis_ids: tuple[str, ...] = ()
    invalidated_hypothesis_ids: tuple[str, ...] = ()
    obs_npz_status: Literal[
        "not_applicable", "unlinked", "already_missing", "rejected_unsafe", "failed_transient",
    ]
    source_cleanup_status: Literal[
        "not_requested", "no_external_captures", "complete", "complete_with_already_missing",
        "partial_unsafe_skipped", "partial_transient_failure",
    ]
    all_requested_files_removed: bool
    file_outcomes: tuple[SourceFileDeletionResult, ...] = ()
    pin_clear_queued: bool = False
    pin_clear_status: PinClearOutcomeStatus = "not_needed"


class CancelDeleteReport(_FrozenRecord):
    run_id: str
    tombstone_id: str
    cancelled: bool = True
    core_deleted_prevented: bool = True
    watcher_rollback_status: WatcherRollbackStatus
    complete_rollback: bool
    restored_watcher_paths: tuple[str, ...] = ()
    receipt_conflicts: tuple[ReceiptRestoreConflict, ...] = ()
    restored_curation_status: Literal["active", "excluded"] | None = None
    restored_session_id: str | None = None


class RestoreTombstoneReport(_FrozenRecord):
    tombstone_id: str
    run_id: str
    restored: bool
    already_restored: bool
    future_ingestion_unblocked: bool
    core_data_resurrected: Literal[False] = False
    requeue_status: RequeueStatus
    requeue_id: str | None = None
    restored_tombstone_ids: tuple[str, ...] = ()


class AnomalousDeleteResolutionReport(_FrozenRecord):
    run_id: str
    tombstone_id: str
    action: Literal["finalize", "cancel"]
    delete_outcome: DeleteRunOutcome | None = None
    cancel_report: CancelDeleteReport | None = None


class ReconcileReport(_FrozenRecord):
    recovered_deletes: tuple[str, ...] = ()
    invariant_recovered_deletes: tuple[str, ...] = ()
    recovered_cancellations: tuple[CancelDeleteReport, ...] = ()
    failed_deletes: tuple[str, ...] = ()
    reconciled_cohorts: tuple[str, ...] = ()
    ambiguous_cohorts: tuple[str, ...] = ()
    drained_pin_clears: int = 0
    superseded_pin_clears: int = 0
    deferred_unverified_pin_clears: int = 0
    pin_clears_deferred: int = 0
    drained_watcher_requeues: int = 0
    errors: tuple[str, ...] = ()


class OutboxRetryReport(_FrozenRecord):
    pin_clears_reset: int
    watcher_requeues_reset: int
    reconcile_report: ReconcileReport | None = None
