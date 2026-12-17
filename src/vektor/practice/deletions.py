"""Recoverable run deletion, cancellation, and tombstone restoration."""

from __future__ import annotations

import json
import logging
import sqlite3
from collections import Counter
from collections.abc import Callable, Sequence
from contextlib import closing
from pathlib import Path
from typing import Literal
from uuid import uuid4
from zipfile import BadZipFile

from vektor.core.schema import RunContext
from vektor.practice.cleanup import check_cleanup_path, unlink_capture
from vektor.practice.db import PracticeStore, create_audit_event
from vektor.practice.deletion_models import (
    AnomalousDeleteResolutionReport,
    CancelDeleteReport,
    ConflictPhase,
    DeleteRunOutcome,
    DeletionCancellingError,
    DeletionIrreversibleError,
    OutboxCorruptionError,
    OutboxRetryReport,
    PendingDeleteRecord,
    PendingDeleteStage,
    PinClearOutcomeStatus,
    PreDeleteSnapshot,
    ReceiptRestoreConflict,
    ReconcileReport,
    RestoreTombstoneReport,
    SourceFileDeletionResult,
    TombstoneNotFoundError,
    UnsafeSourcePathError,
    WatcherReceiptConflictError,
    WatcherRollbackStatus,
    parse_pre_delete_snapshot,
    plan_pin_clear,
)
from vektor.practice.fingerprint import compute_canonical_telemetry_sha256, compute_file_raw_sha256
from vektor.practice.pins import (
    LocalOverlayPinSnapshotReader,
    PinClearExecutionResult,
    PinClearExecutor,
    PinSnapshotReader,
    Stage0PinIdentity,
)
from vektor.practice.tombstones import (
    assert_runs_not_deleting,
    delete_execution_lock,
    lifecycle_operation_lock,
)
from vektor.storage.store import LocalRunStore, ReferenceCitationError, is_owned_observation_path
from vektor.watcher.db import (
    IngestReceiptRecord,
    PriorWatcherReceiptState,
    Stage1ReceiptMarker,
    WatcherReceiptConflict,
    WatcherStore,
)
from vektor.watcher.readiness import SUPPORTED_TELEMETRY_EXTENSIONS

logger = logging.getLogger(__name__)
_FORWARD_RECOVERY_STAGES = frozenset({
    "recorded", "watcher_tombstoning", "watcher_tombstoned", "core_deleted", "source_unlinked",
})
_CORE_DELETED_STAGES = frozenset({"core_deleted", "source_unlinked", "finalized"})


class DeletionService:
    """Apply the staged deletion protocol under the Slice 1 process locks."""

    def __init__(
        self,
        *,
        base_dir: Path | str,
        run_store: LocalRunStore,
        practice_store: PracticeStore | None = None,
        watcher_store: WatcherStore | None = None,
        pin_snapshot_reader: PinSnapshotReader | None = None,
        pin_clear_executor: PinClearExecutor | None = None,
        on_store_mutated: Callable[[], None] | None = None,
    ) -> None:
        self.base_dir = Path(base_dir).expanduser().resolve()
        self.run_store = run_store
        if run_store.base_dir.resolve() != self.base_dir:
            raise ValueError("Practice and run stores must share the lifecycle directory")
        self.practice_store = practice_store or PracticeStore(self.base_dir / "practice.db")
        if (
            self.practice_store.base_dir.resolve() != self.base_dir
            or self.practice_store.db_path != self.base_dir / "practice.db"
            or (
                watcher_store is not None
                and watcher_store.db_path.parent.resolve() != self.base_dir
            )
        ):
            raise ValueError("Practice and watcher stores must share the lifecycle directory")
        self.watcher_store = watcher_store
        self.pin_snapshot_reader = (
            pin_snapshot_reader
            or getattr(pin_clear_executor, "snapshot_reader", None)
            or LocalOverlayPinSnapshotReader(self.base_dir)
        )
        self.pin_clear_executor = pin_clear_executor
        self._on_store_mutated = on_store_mutated

    def _notify(self) -> None:
        if self._on_store_mutated is not None:
            self._on_store_mutated()

    def _core_run(self, run_id: str) -> sqlite3.Row | None:
        with self.run_store._connect() as conn:
            return conn.execute(
                "SELECT run_id, player_id, comparability_key, is_reference, context_json, "
                "obs_npz_path FROM runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()

    def _get_pending(self, run_id: str) -> PendingDeleteRecord:
        record = self.practice_store.get_pending_delete(run_id)
        if record is None:
            raise OutboxCorruptionError(f"Missing pending delete for {run_id}")
        return record

    def _read_snapshot(self, pending: PendingDeleteRecord) -> PreDeleteSnapshot:
        snapshot = parse_pre_delete_snapshot(
            pending.pre_delete_snapshot_json,
            prefs_path=str(self.base_dir / "overlay_prefs.json"),
        )
        if snapshot.run_id != pending.run_id:
            raise OutboxCorruptionError("Snapshot run ID disagrees with its deletion outbox row")
        paths = tuple(prior.source_path for prior in snapshot.prior_watcher_receipts)
        if len(paths) != len(set(paths)) or set(paths) - set(snapshot.source_paths):
            raise OutboxCorruptionError("Snapshot has inconsistent watcher receipt paths")
        if snapshot.prior_curation_exists and (
            snapshot.prior_curation_status not in ("active", "excluded")
            or not snapshot.prior_curation_created_at
            or not snapshot.prior_curation_updated_at
        ):
            raise OutboxCorruptionError("Snapshot is missing the previous run curation")
        if snapshot.prior_session_id is not None and (
            not snapshot.prior_session_assigned_by or not snapshot.prior_session_assigned_at
        ):
            raise OutboxCorruptionError("Snapshot is missing the previous session assignment")
        if snapshot.planned_pin_clear is not None and (
            snapshot.planned_pin_clear.map_uid != snapshot.map_or_seed
            or snapshot.planned_pin_clear.comparability_key != snapshot.comparability_key
            or snapshot.planned_pin_clear.stage0_pin_identity.map_uid != snapshot.map_or_seed
        ):
            raise OutboxCorruptionError("Snapshot pin target disagrees with the deleted run")
        if snapshot.stage0_pin_identity is not None and (
            snapshot.stage0_pin_identity.map_uid != snapshot.map_or_seed
            or (snapshot.planned_pin_clear is not None
                and snapshot.stage0_pin_identity != snapshot.planned_pin_clear.stage0_pin_identity)
        ):
            raise OutboxCorruptionError("Inconsistent Stage 0 pin identities")
        return snapshot

    def _prepare_delete(
        self, row: sqlite3.Row, *, force: bool, delete_source_file: bool, reason: str
    ) -> PreDeleteSnapshot:
        run_id, key = row["run_id"], row["comparability_key"]
        context = RunContext.model_validate_json(row["context_json"])
        # A private SQLite copy lets Slice 1's actual cascade logic perform the preview
        # and citation checks. Stage 0 leaves the real canonical database read-only.
        with closing(sqlite3.connect(":memory:")) as preview:
            preview.row_factory = sqlite3.Row
            with self.run_store._connect() as conn:
                conn.backup(preview)
            report = self.run_store._execute_delete_run_tx(preview, run_id, force=force)
            empty_group = preview.execute(
                "SELECT 1 FROM runs WHERE comparability_key = ? LIMIT 1", (key,)
            ).fetchone() is None
        curation = self.practice_store.get_curation(run_id)
        membership = self.practice_store.get_run_session(run_id)
        receipts = ()
        if self.watcher_store is not None:
            receipts = tuple(
                receipt for receipt in self.watcher_store.list_all_receipts()
                if receipt.run_id == run_id
            )
        hashes = {receipt.content_sha256 for receipt in receipts if receipt.content_sha256}
        try:
            telemetry_sha256 = compute_canonical_telemetry_sha256(self.run_store.load_run(run_id))
        except (BadZipFile, EOFError, OSError, ValueError, KeyError, IndexError) as exc:
            telemetry_sha256 = None
            logger.warning("Cannot fingerprint the canonical archive for %s: %s", run_id, exc)
            for receipt in receipts:
                if receipt.content_sha256:
                    continue
                try:
                    path = check_cleanup_path(
                        receipt.source_path, self._watch_roots(), SUPPORTED_TELEMETRY_EXTENSIONS,
                    )
                    prior = PriorWatcherReceiptState.from_receipt(receipt)
                    self._verify_capture_identity(path, prior)
                    hashes.add(compute_file_raw_sha256(path))
                except (OSError, UnsafeSourcePathError):
                    continue
        identity = self.pin_snapshot_reader.capture_pin_identity(context.map_or_seed)
        planned = plan_pin_clear(
            context.map_or_seed, key, report.cascaded_hypothesis_ids, empty_group, identity,
        )
        return PreDeleteSnapshot(
            operation_nonce=str(uuid4()), run_id=run_id, comparability_key=key,
            map_or_seed=context.map_or_seed, player_id=row["player_id"],
            is_reference=bool(row["is_reference"]), force_delete=force,
            delete_source_file=delete_source_file, reason=reason,
            obs_npz_path=(
                str(Path(row["obs_npz_path"]).absolute()) if row["obs_npz_path"] else None
            ),
            telemetry_sha256=telemetry_sha256,
            raw_file_sha256=next(iter(hashes)) if len(hashes) == 1 else None,
            source_paths=tuple(receipt.source_path for receipt in receipts),
            prior_watcher_receipts=tuple(
                PriorWatcherReceiptState.from_receipt(receipt) for receipt in receipts
            ),
            prior_curation_exists=curation is not None,
            prior_curation_status=curation.curation_status if curation else None,
            prior_curation_reason=curation.reason if curation else None,
            prior_curation_notes=curation.notes if curation else None,
            prior_curation_created_at=curation.created_at if curation else None,
            prior_curation_updated_at=curation.updated_at if curation else None,
            prior_session_id=membership.session_id if membership else None,
            prior_session_assigned_by=membership.assigned_by if membership else None,
            prior_session_assigned_at=membership.assigned_at if membership else None,
            candidate_cascaded_hypothesis_ids=report.cascaded_hypothesis_ids,
            candidate_invalidated_hypothesis_ids=report.invalidated_hypothesis_ids,
            affected_attribution_ids=(
                *report.updated_attribution_ids, *report.cascaded_attribution_ids,
            ),
            affected_snapshot_ids=(*report.updated_snapshot_ids, *report.deleted_snapshot_ids),
            will_empty_comparability_group=empty_group, planned_pin_clear=planned,
            stage0_pin_identity=identity,
        )

    def delete_run(
        self,
        run_id: str,
        *,
        force: bool = False,
        delete_source_file: bool = False,
        reason: str = "deleted_by_operator",
    ) -> DeleteRunOutcome:
        if not reason.strip():
            raise ValueError("A deletion reason is required")
        with delete_execution_lock(self.base_dir):
            with lifecycle_operation_lock(self.base_dir):
                pending = self.practice_store.get_pending_delete(run_id)
                if pending is None:
                    row = self._core_run(run_id)
                    active = self.practice_store.get_active_tombstone(run_id)
                    if row is None and active is not None:
                        status = self.practice_store.pin_clear_status(active.tombstone_id)
                        return self._delete_outcome(
                            run_id, active.tombstone_id, "finalized", already_deleted=True,
                            requested_sources=False, pin_status=status,
                        )
                    if row is None:
                        raise KeyError(run_id)
                    if active is not None:
                        raise OutboxCorruptionError("The live run already has an active tombstone")
                    assert_runs_not_deleting(self.base_dir, [run_id])
                    snapshot = self._prepare_delete(
                        row, force=force, delete_source_file=delete_source_file, reason=reason,
                    )
                    self.practice_store.record_pending_delete_tx(str(uuid4()), snapshot)
                    pending = self._get_pending(run_id)
                else:
                    self._assert_forward_allowed(pending, force=force)
                    snapshot = self._read_snapshot(pending)
                    if (force and not snapshot.force_delete) or (
                        delete_source_file and not snapshot.delete_source_file
                    ):
                        snapshot = snapshot.model_copy(update={
                            "force_delete": force or snapshot.force_delete,
                            "delete_source_file": delete_source_file or snapshot.delete_source_file,
                        })
                        self.practice_store.upgrade_pending_delete_tx(pending, snapshot)
                        pending = self._get_pending(run_id)
            outcome, _ = self._advance(pending, snapshot)
        self._notify()
        return outcome

    @staticmethod
    def _assert_forward_allowed(pending: PendingDeleteRecord, *, force: bool) -> None:
        if pending.stage == "cancelling":
            raise DeletionCancellingError([pending.run_id])
        if pending.stage == "stage1_conflict":
            raise WatcherReceiptConflictError(pending.last_error or "Watcher recovery conflict")
        if pending.stage == "reconcile_failed":
            raise OutboxCorruptionError(pending.last_error or "Deletion requires resolution")
        if pending.stage == "citation_conflict" and not force:
            raise ReferenceCitationError(pending.last_error or "A reference is still cited")

    @staticmethod
    def _receipt_conflicts(
        pending: PendingDeleteRecord,
        phase: ConflictPhase,
        conflicts: Sequence[WatcherReceiptConflict],
    ) -> tuple[ReceiptRestoreConflict, ...]:
        return tuple(
            ReceiptRestoreConflict(
                conflict_id=str(uuid4()), tombstone_id=pending.tombstone_id,
                run_id=pending.run_id, source_path=conflict.source_path, conflict_phase=phase,
                expected_stage1_revision=conflict.expected_stage1_revision,
                actual_watcher_revision=conflict.actual_watcher_revision,
                expected_stage1_updated_at=conflict.expected_stage1_updated_at,
                actual_status=conflict.actual.status if conflict.actual else "missing",
                actual_last_error=conflict.actual.last_error if conflict.actual else None,
                actual_updated_at=conflict.actual.updated_at if conflict.actual else "",
                detail=conflict.detail,
            )
            for conflict in conflicts
        )

    @staticmethod
    def _watcher_target_still_ignored(
        receipt: IngestReceiptRecord | None, prior: PriorWatcherReceiptState
    ) -> bool:
        return receipt is not None and (
            receipt.status == "ignored" and receipt.last_error == "deleted_by_operator"
            and receipt.run_id == prior.run_id and receipt.source_id == prior.source_id
            and receipt.content_sha256 == prior.content_sha256
            and receipt.file_size == prior.file_size and receipt.mtime_ns == prior.mtime_ns
            and receipt.source_missing == prior.source_missing
        )

    def _stage_watcher(self, pending: PendingDeleteRecord, snapshot: PreDeleteSnapshot) -> bool:
        recovering = pending.stage == "watcher_tombstoning"
        priors = tuple(
            prior for prior in snapshot.prior_watcher_receipts
            if prior.status not in ("ignored", "failed")
        )
        paths = tuple(prior.source_path for prior in priors)
        if recovering and pending.stage1_target_paths != paths:
            raise OutboxCorruptionError("Watcher checkpoint targets disagree with Stage 0")
        watcher = self.watcher_store
        if recovering and watcher is None and paths:
            raise WatcherReceiptConflictError("Watcher store is required to resume Stage 1")
        if watcher is None or not priors:
            with lifecycle_operation_lock(self.base_dir):
                self.practice_store.mark_watcher_tombstoned_tx(
                    pending.run_id, (), watcher_revision=None, recovery_mode="skipped_no_targets",
                )
            return False
        if not recovering:
            with lifecycle_operation_lock(self.base_dir):
                self.practice_store.mark_watcher_tombstoning_tx(pending.run_id, paths)
        result = watcher.mark_receipts_ignored_snapshot(priors)
        if result.committed:
            with lifecycle_operation_lock(self.base_dir):
                self.practice_store.mark_watcher_tombstoned_tx(
                    pending.run_id, result.markers, watcher_revision=result.revision,
                    recovery_mode="normal_step1b",
                )
            return False
        if recovering:
            # The query deliberately checks the forward exclusion invariant only.
            receipts_by_path = {
                receipt.source_path: receipt for receipt in watcher.list_all_receipts()
            }
            current = tuple(receipts_by_path.get(path) for path in paths)
            if all(self._watcher_target_still_ignored(receipt, prior)
                   for receipt, prior in zip(current, priors, strict=True)):
                detail = "Watcher receipts satisfy the persisted deletion intent after recovery"
                markers = tuple(
                    Stage1ReceiptMarker.from_receipt(receipt, stage1_watcher_revision=None)
                    for receipt in current if receipt is not None
                )
                with lifecycle_operation_lock(self.base_dir):
                    self.practice_store.mark_watcher_tombstoned_tx(
                        pending.run_id, markers, watcher_revision=None,
                        recovery_mode="post_step1b_invariant_only",
                        audit_event=create_audit_event(
                            pending.tombstone_id, pending.run_id, "stage1_invariant_recovery",
                            detail, recovery_mode="post_step1b_invariant_only",
                        ),
                    )
                logger.warning("%s: %s", pending.run_id, detail)
                return True
        detail = "Watcher receipts changed after Stage 0"
        conflicts = self._receipt_conflicts(
            pending, "stage1_recovery" if recovering else "stage1_precheck", result.conflicts
        )
        with lifecycle_operation_lock(self.base_dir):
            self.practice_store.mark_stage1_conflict_tx(
                pending.run_id, conflicts, detail=detail,
                audit_event=create_audit_event(
                    pending.tombstone_id, pending.run_id, "stage1_conflict_detected", detail
                ),
            )
        raise WatcherReceiptConflictError(detail)

    def _advance(
        self,
        pending: PendingDeleteRecord,
        snapshot: PreDeleteSnapshot,
        *,
        drain_pin: bool = True,
    ) -> tuple[DeleteRunOutcome, bool]:
        run_id, tombstone_id, stage = pending.run_id, pending.tombstone_id, pending.stage
        invariant_recovered = False
        report = None
        if stage not in _CORE_DELETED_STAGES and self._core_run(run_id) is None:
            detail = "Canonical run is absent before the durable core-deleted checkpoint"
            self._flag_anomaly(run_id, tombstone_id, detail)
            raise OutboxCorruptionError(detail)
        if stage in ("recorded", "watcher_tombstoning"):
            invariant_recovered = self._stage_watcher(pending, snapshot)
            stage = "watcher_tombstoned"
        if stage in ("watcher_tombstoned", "citation_conflict"):
            with lifecycle_operation_lock(self.base_dir):
                try:
                    report = self.run_store._delete_run_staged_recovery(
                        run_id, force=snapshot.force_delete
                    )
                except ReferenceCitationError as exc:
                    self.practice_store.mark_citation_conflict_tx(run_id, str(exc))
                    raise
                if not report.deleted:
                    detail = "Canonical run disappeared before its staged core deletion"
                    self._flag_anomaly(run_id, tombstone_id, detail)
                    raise OutboxCorruptionError(detail)
                with self.run_store._connect() as conn:
                    empty_group = conn.execute(
                        "SELECT 1 FROM runs WHERE comparability_key = ? LIMIT 1",
                        (snapshot.comparability_key,),
                    ).fetchone() is None
                identity = snapshot.stage0_pin_identity
                if identity is None:
                    identity = (
                        snapshot.planned_pin_clear.stage0_pin_identity if snapshot.planned_pin_clear
                        else Stage0PinIdentity(
                            identity_mode="unverified", capture_status="unverified",
                            prefs_path=str(self.base_dir / "overlay_prefs.json"),
                            map_uid=snapshot.map_or_seed,
                            capture_detail="The original delete did not capture a pin identity",
                        )
                    )
                snapshot = snapshot.model_copy(update={
                    "candidate_cascaded_hypothesis_ids": report.cascaded_hypothesis_ids,
                    "candidate_invalidated_hypothesis_ids": report.invalidated_hypothesis_ids,
                    "will_empty_comparability_group": empty_group,
                    "planned_pin_clear": plan_pin_clear(
                        snapshot.map_or_seed, snapshot.comparability_key,
                        report.cascaded_hypothesis_ids, empty_group, identity,
                    ),
                })
                self.practice_store.mark_core_deleted_tx(run_id, tombstone_id, snapshot=snapshot)
                stage = "core_deleted"
        if stage in _CORE_DELETED_STAGES and self._core_run(run_id) is not None:
            detail = "Canonical run still exists after the core-deleted checkpoint"
            self._flag_anomaly(run_id, tombstone_id, detail)
            raise OutboxCorruptionError(detail)
        if stage == "core_deleted":
            stage = self._cleanup_files(snapshot, tombstone_id)
        pin_status: PinClearOutcomeStatus = "not_needed"
        if stage == "source_unlinked":
            with lifecycle_operation_lock(self.base_dir):
                clear_id = self.practice_store.finalize_pending_delete_tx(
                    run_id, tombstone_id, snapshot,
                )
                if clear_id is not None:
                    pin_status = "pending"
                    if drain_pin and self.pin_clear_executor is not None:
                        pin_rows, _ = self.practice_store.list_pending_outbox_items()
                        row = next(row for row in pin_rows if row["clear_id"] == clear_id)
                        pin_status = self._drain_pin(row)
            stage = "finalized"
        return self._delete_outcome(
            run_id, tombstone_id, stage,
            requested_sources=snapshot.delete_source_file, pin_status=pin_status,
            cascaded=snapshot.candidate_cascaded_hypothesis_ids,
            invalidated=snapshot.candidate_invalidated_hypothesis_ids,
        ), invariant_recovered

    def _watch_roots(self) -> tuple[Path, ...]:
        return (
            tuple(Path(source.root_path) for source in self.watcher_store.list_sources())
            if self.watcher_store is not None else ()
        )

    def _cleanup_files(
        self, snapshot: PreDeleteSnapshot, tombstone_id: str
    ) -> PendingDeleteStage:
        previous = {
            (item.file_kind, item.file_path): item
            for item in self.practice_store.list_tombstone_file_outcomes(tombstone_id)
        }
        results: list[SourceFileDeletionResult] = []
        if snapshot.obs_npz_path is not None:
            saved = previous.get(("obs_npz", snapshot.obs_npz_path))
            if saved is None or saved.status == "failed_transient":
                with lifecycle_operation_lock(self.base_dir):
                    roots = (
                        (self.run_store.obs_dir,)
                        if is_owned_observation_path(
                            self.run_store.obs_dir, snapshot.run_id, Path(snapshot.obs_npz_path)
                        ) else ()
                    )
                    results.append(unlink_capture(
                        snapshot.obs_npz_path, "obs_npz", roots, (".npz",)
                    ))
        if snapshot.delete_source_file:
            roots = self._watch_roots()
            priors = {item.source_path: item for item in snapshot.prior_watcher_receipts}
            for path in dict.fromkeys(snapshot.source_paths):
                saved = previous.get(("source_capture", path))
                if saved is not None and saved.status != "failed_transient":
                    continue
                prior_receipt = priors.get(path)
                result = unlink_capture(
                    path, "source_capture", roots, SUPPORTED_TELEMETRY_EXTENSIONS,
                    validate_identity=lambda target, prior=prior_receipt: (
                        self._verify_capture_identity(target, prior)
                    ),
                )
                if result.status in ("unlinked", "already_missing") and self.watcher_store:
                    try:
                        self.watcher_store.mark_source_missing(path, missing=True)
                    except sqlite3.Error as exc:
                        result = result.model_copy(
                            update={"status": "failed_transient", "detail": str(exc)}
                        )
                results.append(result)
        transient = [item for item in results if item.status == "failed_transient"]
        next_stage: PendingDeleteStage = "core_deleted" if transient else "source_unlinked"
        self.practice_store.record_file_outcomes_and_advance_stage_tx(
            snapshot.run_id, tombstone_id, results, next_stage=next_stage,
            last_error=transient[0].detail if transient else None,
        )
        return next_stage

    @staticmethod
    def _verify_capture_identity(
        path: Path, prior: PriorWatcherReceiptState | None
    ) -> None:
        info = path.lstat()
        if prior is None or not (
            prior.content_sha256 or (prior.file_size is not None and prior.mtime_ns is not None)
        ):
            raise UnsafeSourcePathError("No recorded identity for this capture")
        if (
            (prior.file_size is not None and prior.file_size != info.st_size)
            or (prior.mtime_ns is not None and prior.mtime_ns != info.st_mtime_ns)
            or (prior.content_sha256 and prior.content_sha256 != compute_file_raw_sha256(path))
        ):
            raise UnsafeSourcePathError("Capture changed after the recorded receipt")

    def _delete_outcome(
        self,
        run_id: str,
        tombstone_id: str,
        stage: PendingDeleteStage,
        *,
        requested_sources: bool,
        pin_status: PinClearOutcomeStatus,
        cascaded: tuple[str, ...] = (),
        invalidated: tuple[str, ...] = (),
        already_deleted: bool = False,
    ) -> DeleteRunOutcome:
        outcomes = self.practice_store.list_tombstone_file_outcomes(tombstone_id)
        obs = next((item for item in outcomes if item.file_kind == "obs_npz"), None)
        captures = {item.status for item in outcomes if item.file_kind == "source_capture"}
        if "failed_transient" in captures:
            source = "partial_transient_failure"
        elif "rejected_unsafe" in captures or (requested_sources and self.watcher_store is None):
            source = "partial_unsafe_skipped"
        elif "already_missing" in captures:
            source = "complete_with_already_missing"
        elif captures:
            source = "complete"
        elif requested_sources:
            source = "no_external_captures"
        else:
            source = "not_requested"
        return DeleteRunOutcome(
            run_id=run_id, tombstone_id=tombstone_id, deleted=not already_deleted,
            already_deleted=already_deleted, stage=stage,
            cascaded_hypothesis_ids=cascaded, invalidated_hypothesis_ids=invalidated,
            obs_npz_status=obs.status if obs is not None else "not_applicable",
            source_cleanup_status=source,
            all_requested_files_removed=(
                stage == "finalized"
                and (obs is None or obs.status in ("unlinked", "already_missing"))
                and source not in ("partial_unsafe_skipped", "partial_transient_failure")
            ),
            file_outcomes=tuple(outcomes), pin_clear_queued=pin_status != "not_needed",
            pin_clear_status=pin_status,
        )

    def cancel_pending_delete(self, run_id: str) -> CancelDeleteReport:
        with delete_execution_lock(self.base_dir):
            pending = self.practice_store.get_pending_delete(run_id)
            if pending is None:
                if self.practice_store.get_active_tombstone(run_id) is not None:
                    raise DeletionIrreversibleError(run_id)
                raise TombstoneNotFoundError(run_id)
            report = self._cancel(pending, self._read_snapshot(pending))
        self._notify()
        return report

    def _cancel(
        self,
        pending: PendingDeleteRecord,
        snapshot: PreDeleteSnapshot,
        *,
        override_reason: str | None = None,
    ) -> CancelDeleteReport:
        run_id, tombstone_id = pending.run_id, pending.tombstone_id
        with lifecycle_operation_lock(self.base_dir):
            if pending.stage in _CORE_DELETED_STAGES or self._core_run(run_id) is None:
                raise DeletionIrreversibleError(run_id)
            if pending.stage == "reconcile_failed" and override_reason is None:
                raise OutboxCorruptionError("Use explicit anomalous deletion resolution")
            previous = pending.pre_cancel_stage if pending.stage == "cancelling" else pending.stage
            if previous == "reconcile_failed":
                previous = None
            if pending.stage != "cancelling":
                self.practice_store.mark_cancelling_tx(run_id, pre_cancel_stage=previous)
        watcher = self.watcher_store
        rollback_status: WatcherRollbackStatus
        restored_paths: tuple[str, ...] = ()
        conflicts: tuple[ReceiptRestoreConflict, ...] = ()
        if previous in ("recorded", "stage1_conflict"):
            rollback_status = "skipped_not_modified"
        elif pending.stage1_recovery_mode == "skipped_no_targets" or (
            not pending.stage1_markers and not pending.stage1_target_paths
            and not snapshot.prior_watcher_receipts
        ):
            rollback_status = "not_applicable"
        else:
            rollback_status = "conflict_preserved"
            priors = {prior.source_path: prior for prior in snapshot.prior_watcher_receipts}
            markers = pending.stage1_markers
            if watcher is not None and pending.stage1_watcher_revision is not None and markers:
                if {marker.source_path for marker in markers} != set(pending.stage1_target_paths):
                    raise OutboxCorruptionError("Cancellation checkpoint has inconsistent markers")
                if any(marker.source_path not in priors for marker in markers):
                    raise OutboxCorruptionError("Cancellation marker has no Stage 0 receipt")
                result = watcher.restore_receipts_batch_if_unchanged(
                    [(priors[marker.source_path], marker) for marker in markers]
                )
                if result.committed:
                    rollback_status, restored_paths = "restored_all", result.restored_paths
                else:
                    conflicts = self._receipt_conflicts(pending, "cancel_restore", result.conflicts)
            if rollback_status == "conflict_preserved" and not conflicts:
                conflicts = self._receipt_conflicts(
                    pending, "cancel_restore", [
                        WatcherReceiptConflict(
                            source_path=path,
                            actual=watcher.get_receipt(path) if watcher is not None else None,
                            detail="No durable watcher checkpoint for rollback",
                        )
                        for path in pending.stage1_target_paths or snapshot.source_paths
                    ]
                )
        audit = (
            create_audit_event(
                tombstone_id, run_id, "cancel_conflict_preserved",
                "Cancellation preserved current watcher receipts because rollback was unverified",
            )
            if rollback_status == "conflict_preserved" else None
        )
        resolution_audit = (
            create_audit_event(tombstone_id, run_id, "anomalous_delete_resolved", override_reason)
            if override_reason is not None else None
        )
        with lifecycle_operation_lock(self.base_dir):
            if self._core_run(run_id) is None:
                self._flag_anomaly(
                    run_id, tombstone_id, "Canonical run vanished during cancellation",
                )
                raise DeletionIrreversibleError(run_id)
            self.practice_store.complete_cancel_pending_delete_tx(
                run_id, tombstone_id, snapshot, conflicts=conflicts,
                supersede_stage1_conflicts=previous in ("recorded", "stage1_conflict"),
                audit_event=audit, resolution_audit=resolution_audit,
            )
        return CancelDeleteReport(
            run_id=run_id, tombstone_id=tombstone_id, watcher_rollback_status=rollback_status,
            complete_rollback=rollback_status != "conflict_preserved",
            restored_watcher_paths=restored_paths, receipt_conflicts=conflicts,
            restored_curation_status=snapshot.prior_curation_status,
            restored_session_id=snapshot.prior_session_id,
        )

    def _flag_anomaly(self, run_id: str, tombstone_id: str, detail: str) -> None:
        with lifecycle_operation_lock(self.base_dir):
            self.practice_store.mark_reconcile_failed_tx(
                run_id, detail=detail,
                audit_event=create_audit_event(
                    tombstone_id, run_id, "anomalous_delete_flagged", detail
                ),
            )

    def resolve_anomalous_delete(
        self, run_id: str, *, action: Literal["finalize", "cancel"], reason: str
    ) -> AnomalousDeleteResolutionReport:
        if not reason.strip():
            raise ValueError("A resolution reason is required")
        with delete_execution_lock(self.base_dir):
            pending = self._get_pending(run_id)
            if pending.stage != "reconcile_failed":
                raise ValueError("Deletion does not require explicit resolution")
            snapshot = self._read_snapshot(pending)
            tombstone_id = pending.tombstone_id
            if action == "cancel":
                cancelled = self._cancel(pending, snapshot, override_reason=reason)
                result = AnomalousDeleteResolutionReport(
                    run_id=run_id, tombstone_id=tombstone_id, action=action,
                    cancel_report=cancelled,
                )
            elif action == "finalize":
                with lifecycle_operation_lock(self.base_dir):
                    if self._core_run(run_id) is not None:
                        raise ValueError("The canonical run must be absent before finalization")
                    self.practice_store.mark_core_deleted_tx(
                        run_id, tombstone_id,
                        audit_event=create_audit_event(
                            tombstone_id, run_id, "anomalous_delete_resolved", reason,
                        ),
                    )
                outcome, _ = self._advance(self._get_pending(run_id), snapshot)
                result = AnomalousDeleteResolutionReport(
                    run_id=run_id, tombstone_id=tombstone_id, action=action, delete_outcome=outcome,
                )
            else:
                raise ValueError(f"Unsupported resolution action: {action}")
        self._notify()
        return result

    def _drain_pin(self, row: sqlite3.Row) -> PinClearOutcomeStatus:
        if self.pin_clear_executor is None:
            return "pending"
        try:
            result = self.pin_clear_executor.execute(dict(row))
        except (OSError, sqlite3.Error) as exc:
            result = PinClearExecutionResult(
                status="pending", resolution_code="executor_unavailable", detail=str(exc)
            )
        audit = None
        if result.status in ("superseded", "deferred_unverified"):
            audit = create_audit_event(
                row["tombstone_id"], row["run_id"],
                "pin_clear_superseded" if result.status == "superseded"
                else "pin_clear_deferred_unverified",
                result.detail or result.resolution_code,
            )
        return self.practice_store.record_pin_clear_resolution_tx(
            row["clear_id"], status=result.status, resolution_code=result.resolution_code,
            detail=result.detail, observed_pin_json=result.observed_pin_json, audit_event=audit,
        )

    def _drain_requeue(self, row: sqlite3.Row) -> str:
        watcher = self.watcher_store
        if row["superseded"]:
            return self.practice_store.update_requeue_status(
                row["requeue_id"], status="failed",
                error="A matching deletion superseded this restore",
            )
        if (
            watcher is None
            or self.practice_store.get_active_tombstone(row["run_id"]) is not None
            or self.practice_store.get_pending_stage(row["run_id"]) is not None
        ):
            return "pending"
        try:
            roots = self._watch_roots()
            paths = []
            for raw in json.loads(row["source_paths_json"]):
                if not isinstance(raw, str):
                    raise ValueError("Invalid path in restored tombstone")
                try:
                    path = check_cleanup_path(raw, roots, SUPPORTED_TELEMETRY_EXTENSIONS)
                    path.lstat()
                    paths.append(raw)
                except (FileNotFoundError, UnsafeSourcePathError):
                    continue
            if paths:
                requeued = set(watcher.requeue_deleted_receipts_at_paths(row["run_id"], paths))
                # A crash can leave the watcher ahead of its practice checkpoint.
                # Accept only a matching receipt already on the ingestion path.
                for path in paths:
                    if path in requeued:
                        continue
                    receipt = watcher.get_receipt(path)
                    if receipt is None or receipt.run_id != row["run_id"] or receipt.status not in (
                        "pending_settle", "duplicate", "ingested",
                    ):
                        raise ValueError("No matching watcher receipt could be requeued")
            status = "applied" if paths else "source_missing"
            return self.practice_store.update_requeue_status(row["requeue_id"], status=status)
        except (OSError, sqlite3.Error, ValueError) as exc:
            return self.practice_store.update_requeue_status(
                row["requeue_id"], status="pending", error=str(exc),
            )

    def restore_tombstone(
        self, tombstone_id: str, *, reason: str, requeue_watcher: bool = False
    ) -> RestoreTombstoneReport:
        with delete_execution_lock(self.base_dir):
            with lifecycle_operation_lock(self.base_dir):
                report = self.practice_store.restore_tombstone_tx(
                    tombstone_id, reason=reason, requeue_watcher=requeue_watcher,
                )
            if report.requeue_status == "pending" and report.future_ingestion_unblocked:
                _, rows = self.practice_store.list_pending_outbox_items()
                targets = {tombstone_id, *report.restored_tombstone_ids}
                for row in rows:
                    if row["tombstone_id"] in targets:
                        status = self._drain_requeue(row)
                        if row["tombstone_id"] == tombstone_id:
                            report = report.model_copy(update={"requeue_status": status})
        self._notify()
        return report

    def reconcile(self) -> ReconcileReport:
        recovered: list[str] = []
        invariant_recovered: list[str] = []
        cancelled: list[CancelDeleteReport] = []
        failed: list[str] = []
        pin_statuses: Counter[str] = Counter()
        drained_requeues = 0
        errors: list[str] = []
        with delete_execution_lock(self.base_dir):
            recover = getattr(self.pin_clear_executor, "recover_generations", None)
            if recover is not None:
                try:
                    recover()
                except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
                    errors.append(f"pin generation recovery: {exc}")
            for run_id, tombstone_id in self.practice_store.list_pending_delete_ids():
                if self.practice_store.get_pending_stage(run_id) == "reconcile_failed":
                    failed.append(run_id)
                    continue
                try:
                    pending = self._get_pending(run_id)
                    if pending.stage == "cancelling":
                        cancelled.append(self._cancel(pending, self._read_snapshot(pending)))
                    elif pending.stage in _FORWARD_RECOVERY_STAGES:
                        outcome, invariant = self._advance(
                            pending, self._read_snapshot(pending), drain_pin=False,
                        )
                        if invariant:
                            invariant_recovered.append(run_id)
                        if outcome.stage == "finalized":
                            recovered.append(run_id)
                except (DeletionIrreversibleError, OutboxCorruptionError) as exc:
                    failed.append(run_id)
                    if self.practice_store.get_pending_stage(run_id) != "reconcile_failed":
                        self._flag_anomaly(run_id, tombstone_id, str(exc))
                    errors.append(f"{run_id}: {exc}")
                except (
                    ReferenceCitationError, WatcherReceiptConflictError, OSError, sqlite3.Error
                ) as exc:
                    errors.append(f"{run_id}: {exc}")
            reconciled_cohorts, ambiguous_cohorts, cohort_errors = self._reconcile_cohorts()
            pins, requeues = self.practice_store.list_pending_outbox_items()
            for row in requeues:
                try:
                    status = self._drain_requeue(row)
                    if status in ("applied", "source_missing"):
                        drained_requeues += 1
                    elif status == "failed":
                        errors.append(f"{row['requeue_id']}: watcher requeue failed")
                except (OutboxCorruptionError, sqlite3.Error) as exc:
                    errors.append(f"{row['requeue_id']}: {exc}")
            for row in pins:
                try:
                    with lifecycle_operation_lock(self.base_dir):
                        status = self._drain_pin(row)
                    pin_statuses[status] += 1
                    if status == "failed":
                        errors.append(f"{row['clear_id']}: pin clear failed")
                except (OutboxCorruptionError, sqlite3.Error) as exc:
                    errors.append(f"{row['clear_id']}: {exc}")
        if recovered or cancelled:
            self._notify()
        return ReconcileReport(
            recovered_deletes=tuple(recovered),
            invariant_recovered_deletes=tuple(invariant_recovered),
            recovered_cancellations=tuple(cancelled), reconciled_cohorts=reconciled_cohorts,
            ambiguous_cohorts=ambiguous_cohorts, errors=(*errors, *cohort_errors),
            failed_deletes=tuple(failed), drained_pin_clears=pin_statuses["applied"],
            superseded_pin_clears=pin_statuses["superseded"],
            deferred_unverified_pin_clears=pin_statuses["deferred_unverified"],
            pin_clears_deferred=pin_statuses["pending"], drained_watcher_requeues=drained_requeues,
        )

    def _reconcile_cohorts(self) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
        return (), (), ()

    def retry_failed_outbox_items(self) -> OutboxRetryReport:
        with delete_execution_lock(self.base_dir), lifecycle_operation_lock(self.base_dir):
            pins, requeues = self.practice_store.retry_failed_outbox_items()
        return OutboxRetryReport(
            pin_clears_reset=pins, watcher_requeues_reset=requeues,
            reconcile_report=self.reconcile(),
        )
