"""HTTP endpoints for practice sessions, curation, and verification cohorts."""

from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING, Annotated, Literal

from fastapi import APIRouter, Query, Request
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from vektor.pipeline import RunExcludedError
from vektor.practice.cohorts import (
    CohortRunState,
    CohortSessionRole,
    CohortSummary,
    CohortVerificationOutcome,
)
from vektor.practice.deletion_models import (
    AnomalousDeleteResolutionReport,
    CancelDeleteReport,
    DeleteRunOutcome,
    DeletionCancellingError,
    DeletionIrreversibleError,
    OutboxCorruptionError,
    PendingDeleteStage,
    RestoreTombstoneReport,
    TombstoneRecord,
    UnsafeSourcePathError,
    WatcherReceiptConflictError,
)
from vektor.practice.fingerprint import DeletedRunTombstoneError
from vektor.practice.models import (
    CurationRecord,
    PracticeSessionRecord,
    ProgressionReport,
    SessionConflictError,
    SessionRunRecord,
    SessionStatus,
)
from vektor.practice.tombstones import (
    RunLifecycleEligibilityError,
    RunPendingDeletionError,
    TombstoneReadinessError,
)
from vektor.storage.store import HypothesisTransitionConflictError, ReferenceCitationError
from vektor.web.routes import ApiError

if TYPE_CHECKING:
    from vektor.practice.service import PracticeService

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class _PracticeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _SessionScope(_PracticeRequest):
    player_id: NonBlank
    comparability_key: NonBlank
    title: NonBlank | None = None


class _StartSession(_SessionScope):
    notes: str | None = None
    close_existing: bool = True
    focus_hypothesis_id: NonBlank | None = None


class _RenameSession(_PracticeRequest):
    title: NonBlank


class _SplitSession(_RenameSession):
    run_ids: list[NonBlank] = Field(min_length=1)
    notes: str | None = None


class _AssignRun(_PracticeRequest):
    run_id: NonBlank


class _SetReference(_PracticeRequest):
    is_reference: bool


class _ExcludeRun(_PracticeRequest):
    reason: str | None = None
    notes: str | None = None


class _RestoreTombstone(_PracticeRequest):
    reason: NonBlank
    requeue_watcher: bool = False


class _ResolveDelete(_PracticeRequest):
    action: Literal["finalize", "cancel"]
    reason: NonBlank


class _CohortSession(_PracticeRequest):
    session_id: NonBlank | None = None


class _FocusCohort(_CohortSession):
    map_uid: NonBlank | None = None


class _AddCohortSession(_PracticeRequest):
    role: CohortSessionRole = "testing"


class _AcknowledgeCohort(_PracticeRequest):
    decision_note: str | None = None


class _StageRun(_AssignRun):
    state: CohortRunState
    reason: str | None = None


class SessionDetailDTO(PracticeSessionRecord):
    run_ids: list[str]


class TombstoneDTO(TombstoneRecord):
    pending_stage: PendingDeleteStage | None = None


class RunReferenceDTO(BaseModel):
    run_id: str
    is_reference: bool


def practice_api_error(exc: Exception) -> ApiError | None:
    """Translate typed practice and canonical-store errors to the shared HTTP envelope."""
    if isinstance(exc, DeletionCancellingError):
        return ApiError(409, "DELETION_CANCELLING", str(exc), {"run_ids": exc.run_ids})
    if isinstance(exc, RunPendingDeletionError):
        return ApiError(409, "RUN_PENDING_DELETION", str(exc), {"run_ids": exc.run_ids})
    if isinstance(exc, RunExcludedError):
        return ApiError(409, "RUN_EXCLUDED", str(exc), {"run_id": exc.run_id})
    if isinstance(exc, RunLifecycleEligibilityError):
        return ApiError(
            409,
            "LIFECYCLE_STATE_CHANGED",
            exc.detail,
            {"reason": exc.code, "run_ids": exc.run_ids},
        )
    if isinstance(exc, HypothesisTransitionConflictError):
        return ApiError(409, "LIFECYCLE_STATE_CHANGED", str(exc))
    if isinstance(exc, DeletedRunTombstoneError):
        return ApiError(409, "RUN_TOMBSTONED", str(exc))
    if isinstance(exc, ReferenceCitationError):
        return ApiError(409, "REFERENCE_IN_USE", str(exc))
    if isinstance(exc, DeletionIrreversibleError):
        return ApiError(409, "DELETION_IRREVERSIBLE", str(exc))
    if isinstance(exc, WatcherReceiptConflictError):
        return ApiError(409, "WATCHER_RECEIPT_CONFLICT", str(exc))
    if isinstance(exc, SessionConflictError):
        return ApiError(409, "SESSION_CONFLICT", str(exc))
    if isinstance(exc, UnsafeSourcePathError):
        return ApiError(409, "UNSAFE_SOURCE_PATH", str(exc))
    if isinstance(exc, OutboxCorruptionError):
        return ApiError(503, "PRACTICE_OUTBOX_CORRUPT", str(exc))
    if isinstance(
        exc,
        (TombstoneReadinessError, sqlite3.OperationalError, TimeoutError),
    ):
        return ApiError(503, "PRACTICE_STORE_UNREADY", "The practice store is unavailable")
    if isinstance(exc, KeyError):
        return ApiError(404, "NOT_FOUND", str(exc.args[0]) if exc.args else "Resource not found")
    if isinstance(exc, ValueError):
        return ApiError(409, "LIFECYCLE_STATE_CHANGED", str(exc))
    return None


class _PracticeRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def handle_practice(request: Request):
            try:
                return await handle(request)
            except Exception as exc:
                error = practice_api_error(exc)
                if error is None:
                    raise
                raise error from exc

        return handle_practice


def create_practice_router(service: PracticeService | None) -> APIRouter:
    router = APIRouter(prefix="/api", route_class=_PracticeRoute, tags=["practice"])

    def practice() -> PracticeService:
        if service is None:
            raise ApiError(503, "PRACTICE_STORE_UNREADY", "The practice store is unavailable")
        return service

    @router.get("/sessions")
    def list_sessions(
        player_id: str | None = None,
        comparability_key: str | None = None,
        status: SessionStatus | None = None,
    ) -> list[PracticeSessionRecord]:
        return practice().practice_store.list_sessions(
            player_id=player_id, comparability_key=comparability_key, status=status
        )

    @router.post("/sessions", status_code=201)
    def start_session(body: _StartSession) -> PracticeSessionRecord:
        return practice().start_session(**body.model_dump())

    @router.post("/sessions/backfill")
    def backfill_sessions(body: _SessionScope) -> PracticeSessionRecord | None:
        return practice().backfill_unassigned_runs(**body.model_dump(exclude_none=True))

    @router.get("/sessions/{session_id}")
    def get_session(session_id: str) -> SessionDetailDTO:
        store = practice().practice_store
        session = store.get_session(session_id)
        return SessionDetailDTO(
            **session.model_dump(), run_ids=store.list_session_run_ids(session_id)
        )

    @router.patch("/sessions/{session_id}")
    def rename_session(session_id: str, body: _RenameSession) -> PracticeSessionRecord:
        return practice().rename_session(session_id, body.title)

    @router.post("/sessions/{session_id}/close")
    def close_session(session_id: str) -> PracticeSessionRecord:
        return practice().close_session(session_id)

    @router.post("/sessions/{session_id}/split", status_code=201)
    def split_session(session_id: str, body: _SplitSession) -> PracticeSessionRecord:
        return practice().split_session(
            session_id, body.run_ids, title=body.title, notes=body.notes
        )

    @router.post("/sessions/{session_id}/assign")
    def assign_run(session_id: str, body: _AssignRun) -> SessionRunRecord:
        return practice().assign_run_to_session(body.run_id, session_id)

    @router.post("/runs/{run_id}/reference")
    def set_reference(run_id: str, body: _SetReference) -> RunReferenceDTO:
        run = practice().set_run_reference(run_id, body.is_reference)
        return RunReferenceDTO(run_id=run.run_id, is_reference=run.context.is_reference)

    @router.get("/runs/{run_id}/curation")
    def get_curation(run_id: str) -> CurationRecord | None:
        current = practice()
        record = current.practice_store.get_curation(run_id)
        if record is None:
            current.run_store.load_run(run_id)
        return record

    @router.post("/runs/{run_id}/exclude")
    def exclude_run(run_id: str, body: _ExcludeRun | None = None) -> CurationRecord:
        return practice().exclude_run(run_id, **(body or _ExcludeRun()).model_dump())

    @router.post("/runs/{run_id}/restore")
    def restore_run(run_id: str) -> CurationRecord:
        return practice().restore_run(run_id)

    @router.delete("/runs/{run_id}")
    def delete_run(
        run_id: str,
        force: bool = False,
        delete_source_file: bool = False,
        reason: Annotated[str, Query(min_length=1, pattern=r"\S")] = "deleted_by_operator",
    ) -> DeleteRunOutcome:
        return practice().delete_run(
            run_id, force=force, delete_source_file=delete_source_file, reason=reason
        )

    @router.post("/runs/{run_id}/cancel-delete")
    def cancel_delete(run_id: str) -> CancelDeleteReport:
        return practice().cancel_pending_delete(run_id)

    @router.post("/runs/{run_id}/resolve-delete")
    def resolve_delete(run_id: str, body: _ResolveDelete) -> AnomalousDeleteResolutionReport:
        return practice().resolve_anomalous_delete(run_id, action=body.action, reason=body.reason)

    @router.get("/tombstones")
    def list_tombstones(include_restored: bool = False) -> list[TombstoneDTO]:
        store = practice().practice_store
        stages = {row.tombstone_id: row.stage for row in store.list_pending_deletes()}
        return [
            TombstoneDTO(**record.model_dump(), pending_stage=stages.get(record.tombstone_id))
            for record in store.list_tombstones()
            if include_restored or record.status != "restored"
        ]

    @router.post("/tombstones/{tombstone_id}/restore")
    def restore_tombstone(tombstone_id: str, body: _RestoreTombstone) -> RestoreTombstoneReport:
        return practice().restore_tombstone(
            tombstone_id, reason=body.reason, requeue_watcher=body.requeue_watcher
        )

    @router.get("/hypotheses/{hypothesis_id}/cohort")
    def get_cohort(hypothesis_id: str) -> CohortSummary | None:
        current = practice()
        cohort = current.cohorts.get_cohort(hypothesis_id)
        if cohort is None:
            current.run_store.load_hypothesis(hypothesis_id)
        return cohort

    @router.post("/hypotheses/{hypothesis_id}/cohort")
    def start_cohort(hypothesis_id: str, body: _CohortSession | None = None) -> CohortSummary:
        return practice().cohorts.start_testing(
            hypothesis_id, session_id=body.session_id if body else None
        )

    @router.post("/hypotheses/{hypothesis_id}/cohort/sessions/{session_id}")
    def add_cohort_session(
        hypothesis_id: str, session_id: str, body: _AddCohortSession | None = None
    ) -> CohortSummary:
        return practice().cohorts.add_session_to_cohort(
            hypothesis_id, session_id, role=(body or _AddCohortSession()).role
        )

    @router.delete("/hypotheses/{hypothesis_id}/cohort/sessions/{session_id}")
    def remove_cohort_session(hypothesis_id: str, session_id: str) -> CohortSummary:
        return practice().cohorts.remove_session_from_cohort(hypothesis_id, session_id)

    @router.post("/hypotheses/{hypothesis_id}/cohort/acknowledge")
    def acknowledge_cohort(
        hypothesis_id: str, body: _AcknowledgeCohort | None = None
    ) -> CohortSummary:
        return practice().cohorts.acknowledge_terminal_cohort(
            hypothesis_id, decision_note=body.decision_note if body else None
        )

    @router.post("/hypotheses/{hypothesis_id}/focus")
    def focus_cohort(hypothesis_id: str, body: _FocusCohort | None = None) -> CohortSummary:
        return practice().cohorts.focus_cohort(
            hypothesis_id, **(body or _FocusCohort()).model_dump()
        )

    @router.post("/hypotheses/{hypothesis_id}/continue")
    def continue_cohort(hypothesis_id: str, body: _CohortSession | None = None) -> CohortSummary:
        return practice().cohorts.continue_testing(
            hypothesis_id, session_id=body.session_id if body else None
        )

    @router.post("/hypotheses/{hypothesis_id}/reset")
    def reset_cohort(hypothesis_id: str) -> CohortSummary:
        return practice().cohorts.reset_cohort(hypothesis_id)

    @router.get("/hypotheses/{hypothesis_id}/staged-runs")
    def list_staged_runs(hypothesis_id: str) -> list[str]:
        return practice().cohorts.list_staged_cohort_runs(hypothesis_id)

    @router.post("/hypotheses/{hypothesis_id}/staged-runs")
    def update_staged_run(hypothesis_id: str, body: _StageRun) -> CohortSummary:
        cohorts = practice().cohorts
        if body.state == "included":
            return cohorts.stage_cohort_run(hypothesis_id, body.run_id, reason=body.reason)
        return cohorts.exclude_cohort_run(hypothesis_id, body.run_id, reason=body.reason)

    @router.post("/hypotheses/{hypothesis_id}/verify-staged")
    def verify_staged(
        hypothesis_id: str, only_session_id: str | None = None
    ) -> CohortVerificationOutcome:
        return practice().cohorts.verify_staged_cohort(
            hypothesis_id, only_session_id=only_session_id
        )

    @router.get("/progression")
    def get_progression(player_id: NonBlank, comparability_key: NonBlank) -> ProgressionReport:
        return practice().get_progression(player_id, comparability_key)

    return router
