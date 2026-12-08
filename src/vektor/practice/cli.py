"""Typer commands for local practice sessions and run lifecycle operations."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, NoReturn

import typer
from pydantic import BaseModel

from vektor.overlay.prefs import OverlayPrefsStore
from vektor.pipeline import RunExcludedError
from vektor.practice.deletion_models import (
    DeletionCancellingError,
    DeletionIrreversibleError,
    OutboxCorruptionError,
    TombstoneNotFoundError,
    WatcherReceiptConflictError,
)
from vektor.practice.fingerprint import DeletedRunTombstoneError
from vektor.practice.generations import DurablePinGenerationStore
from vektor.practice.models import SessionConflictError, SessionNotFoundError
from vektor.practice.pins import SynchronizedOverlayPinClearExecutor
from vektor.practice.service import PracticeService
from vektor.practice.tombstones import (
    RunLifecycleEligibilityError,
    RunPendingDeletionError,
    TombstoneReadinessError,
)
from vektor.storage.store import (
    HypothesisTransitionConflictError,
    LocalRunStore,
    ReferenceCitationError,
    default_data_dir,
)
from vektor.watcher.db import WatcherStore

DataDir = Annotated[Path | None, typer.Option(help="Override VEKTOR_HOME directory.")]
Player = Annotated[str, typer.Option(help="Player identifier.")]
ComparabilityKey = Annotated[str, typer.Option(help="Comparability key from run history.")]
SessionId = Annotated[str, typer.Argument(help="Practice session ID.")]
RunId = Annotated[str, typer.Argument(help="Canonical run ID.")]
TombstoneId = Annotated[str, typer.Argument(help="Deletion tombstone ID.")]
HypothesisId = Annotated[str, typer.Argument(help="Coaching hypothesis ID.")]
CohortSession = Annotated[str | None, typer.Option("--session", help="Practice session ID.")]

session_app = typer.Typer(help="Manage practice sessions.", no_args_is_help=True)
run_app = typer.Typer(help="Curate and delete canonical runs.", no_args_is_help=True)
cohort_app = typer.Typer(help="Stage and manage hypothesis cohorts.", no_args_is_help=True)
tombstone_app = typer.Typer(
    help="Inspect deletion tombstones and restore ingestion.", no_args_is_help=True
)

_PRACTICE_ERROR_CODES = {
    DeletionCancellingError: "DELETION_CANCELLING",
    RunPendingDeletionError: "RUN_PENDING_DELETION",
    RunExcludedError: "RUN_EXCLUDED",
    DeletedRunTombstoneError: "RUN_TOMBSTONED",
    ReferenceCitationError: "REFERENCE_IN_USE",
    HypothesisTransitionConflictError: "LIFECYCLE_STATE_CHANGED",
    WatcherReceiptConflictError: "WATCHER_RECEIPT_CONFLICT",
    DeletionIrreversibleError: "DELETION_IRREVERSIBLE",
    OutboxCorruptionError: "PRACTICE_OUTBOX_CORRUPT",
    TombstoneNotFoundError: "TOMBSTONE_NOT_FOUND",
    SessionNotFoundError: "SESSION_NOT_FOUND",
    SessionConflictError: "SESSION_CONFLICT",
    TombstoneReadinessError: "PRACTICE_STORE_UNREADY",
    sqlite3.Error: "PRACTICE_STORE_UNREADY",
}


def _open_service(data_dir: Path | None) -> PracticeService:
    base_dir = (data_dir if data_dir is not None else default_data_dir()).expanduser().resolve()
    run_store = LocalRunStore(base_dir)
    prefs_store = OverlayPrefsStore(base_dir)
    generations = DurablePinGenerationStore(base_dir, prefs_store=prefs_store)
    return PracticeService(
        base_dir=base_dir,
        run_store=run_store,
        watcher_store=WatcherStore(base_dir),
        pin_clear_executor=SynchronizedOverlayPinClearExecutor(
            base_dir,
            prefs_store=prefs_store,
            run_db_path=run_store.db_path,
            pin_generation_provider=generations,
            all_pin_writers_lifecycle_locked=True,
        ),
    )


def _fail(code: str, detail: str) -> NoReturn:
    typer.echo(f"{code}: {detail}", err=True)
    raise typer.Exit(1) from None


@contextmanager
def _practice(
    data_dir: Path | None, *, missing_code: str = "RUN_NOT_FOUND"
) -> Iterator[PracticeService]:
    try:
        yield _open_service(data_dir)
    except RunLifecycleEligibilityError as exc:
        _fail(exc.code, exc.detail)
    except tuple(_PRACTICE_ERROR_CODES) as exc:
        code = next(code for error, code in _PRACTICE_ERROR_CODES.items() if isinstance(exc, error))
        _fail(code, str(exc))
    except KeyError as exc:
        _fail(missing_code, str(exc))
    except ValueError as exc:
        _fail("INVALID_PRACTICE_REQUEST", str(exc))
    except OSError as exc:
        _fail("PRACTICE_STORE_UNREADY", str(exc))


def _emit_record(record: BaseModel | None) -> None:
    typer.echo(record.model_dump_json(indent=2) if record is not None else "null")


def _emit_records(records: Sequence[BaseModel]) -> None:
    typer.echo(json.dumps([record.model_dump(mode="json") for record in records], indent=2))


@session_app.command("start")
def start_session(
    comparability_key: ComparabilityKey,
    player_id: Player = "local_player",
    title: Annotated[str | None, typer.Option(help="Session title.")] = None,
    notes: Annotated[str | None, typer.Option(help="Session notes.")] = None,
    close_existing: Annotated[
        bool, typer.Option("--close-existing/--keep-existing", help="Close the current session.")
    ] = True,
    focus_hypothesis_id: Annotated[
        str | None, typer.Option("--focus", help="Focus the new session on a hypothesis.")
    ] = None,
    data_dir: DataDir = None,
) -> None:
    """Start a session for a player and comparability key."""
    with _practice(data_dir, missing_code="HYPOTHESIS_NOT_FOUND") as service:
        session = service.start_session(
            player_id, comparability_key, title=title, notes=notes, close_existing=close_existing,
            focus_hypothesis_id=focus_hypothesis_id,
        )
    _emit_record(session)


@session_app.command("list")
def list_sessions(
    player_id: Annotated[str | None, typer.Option(help="Filter by player.")] = None,
    comparability_key: Annotated[
        str | None, typer.Option(help="Filter by comparability key.")
    ] = None,
    status: Annotated[str | None, typer.Option(help="Filter by open or closed status.")] = None,
    data_dir: DataDir = None,
) -> None:
    """List practice sessions."""
    if status not in (None, "open", "closed"):
        raise typer.BadParameter("Use open or closed", param_hint="--status")
    with _practice(data_dir) as service:
        sessions = service.practice_store.list_sessions(
            player_id=player_id, comparability_key=comparability_key, status=status
        )
    _emit_records(sessions)


@session_app.command("close")
def close_session(session_id: SessionId, data_dir: DataDir = None) -> None:
    """Close a practice session."""
    with _practice(data_dir) as service:
        session = service.close_session(session_id)
    _emit_record(session)


@session_app.command("rename")
def rename_session(session_id: SessionId, title: str, data_dir: DataDir = None) -> None:
    """Set a new title for a practice session."""
    with _practice(data_dir) as service:
        session = service.rename_session(session_id, title)
    _emit_record(session)


@session_app.command("split")
def split_session(
    session_id: SessionId,
    runs: Annotated[list[str], typer.Option("--runs", help="Run ID to move. Repeat for each run.")],
    title: Annotated[str, typer.Option(help="Title of the new session.")],
    notes: Annotated[str | None, typer.Option(help="Notes for the new session.")] = None,
    data_dir: DataDir = None,
) -> None:
    """Move selected session runs into a separate session."""
    with _practice(data_dir) as service:
        session = service.split_session(session_id, runs, title=title, notes=notes)
    _emit_record(session)


@session_app.command("assign")
def assign_session_run(session_id: SessionId, run_id: RunId, data_dir: DataDir = None) -> None:
    """Assign a run to a practice session."""
    with _practice(data_dir) as service:
        membership = service.assign_run_to_session(run_id, session_id)
    _emit_record(membership)


@session_app.command("backfill")
def backfill_sessions(
    comparability_key: ComparabilityKey,
    player_id: Player = "local_player",
    title: Annotated[str, typer.Option(help="Imported session title.")] = "Imported practice",
    data_dir: DataDir = None,
) -> None:
    """Group eligible unassigned runs into an imported session."""
    with _practice(data_dir) as service:
        session = service.backfill_unassigned_runs(player_id, comparability_key, title=title)
    _emit_record(session)


@run_app.command("exclude")
def exclude_run(
    run_id: RunId,
    reason: Annotated[str | None, typer.Option(help="Reason for excluding the run.")] = None,
    notes: Annotated[str | None, typer.Option(help="Additional curation notes.")] = None,
    data_dir: DataDir = None,
) -> None:
    """Exclude a stored run from practice analysis."""
    with _practice(data_dir) as service:
        curation = service.exclude_run(run_id, reason=reason, notes=notes)
    _emit_record(curation)


@run_app.command("restore")
def restore_run(run_id: RunId, data_dir: DataDir = None) -> None:
    """Return an excluded run to practice analysis."""
    with _practice(data_dir) as service:
        curation = service.restore_run(run_id)
    _emit_record(curation)


@run_app.command("delete")
def delete_run(
    run_id: RunId,
    yes: Annotated[bool, typer.Option("--yes", help="Acknowledge permanent run deletion.")] = False,
    force: Annotated[
        bool, typer.Option("--force", help="Allow deletion of a cited reference.")
    ] = False,
    delete_source_file: Annotated[
        bool, typer.Option("--delete-source-file", help="Also remove eligible source captures.")
    ] = False,
    reason: Annotated[
        str, typer.Option(help="Reason stored in the tombstone.")
    ] = "deleted_by_operator",
    data_dir: DataDir = None,
) -> None:
    """Permanently delete a run and create a tombstone."""
    if not yes:
        raise typer.BadParameter("DELETE_ACK_REQUIRED. Use --yes to confirm", param_hint="--yes")
    with _practice(data_dir) as service:
        outcome = service.delete_run(
            run_id, force=force, delete_source_file=delete_source_file, reason=reason
        )
    _emit_record(outcome)
    if outcome.stage != "finalized" or not outcome.all_requested_files_removed:
        _fail("DELETE_CLEANUP_INCOMPLETE", f"Cleanup is incomplete for {run_id}")


@run_app.command("cancel-delete")
def cancel_delete(run_id: RunId, data_dir: DataDir = None) -> None:
    """Cancel a pending deletion before canonical run data is removed."""
    with _practice(data_dir) as service:
        report = service.cancel_pending_delete(run_id)
    _emit_record(report)
    if not report.complete_rollback:
        _fail(
            "WATCHER_RECEIPT_CONFLICT",
            f"Cancellation preserved changed watcher receipts for {run_id}",
        )


@run_app.command("resolve-delete")
def resolve_delete(
    run_id: RunId,
    action: Annotated[str, typer.Option(help="Finalize or cancel an anomalous deletion.")],
    reason: Annotated[str, typer.Option(help="Audit reason for this decision.")],
    data_dir: DataDir = None,
) -> None:
    """Resolve an interrupted deletion after reviewing its evidence."""
    if action not in {"finalize", "cancel"} or not reason.strip():
        raise typer.BadParameter("Choose finalize or cancel and supply a reason.")
    with _practice(data_dir) as service:
        report = service.resolve_anomalous_delete(run_id, action=action, reason=reason)
    _emit_record(report)


@run_app.command("reference")
def set_reference(
    run_id: RunId,
    is_reference: Annotated[
        bool, typer.Option("--reference/--no-reference", help="Set or clear the reference flag.")
    ] = True,
    data_dir: DataDir = None,
) -> None:
    """Change a run's reference flag for future analysis."""
    with _practice(data_dir) as service:
        run = service.set_run_reference(run_id, is_reference)
    typer.echo(json.dumps({"run_id": run.run_id, "is_reference": run.context.is_reference}))


@tombstone_app.command("list")
def list_tombstones(
    status: Annotated[
        str | None, typer.Option(help="Filter by pending, active, restored, or cancelled status.")
    ] = None,
    data_dir: DataDir = None,
) -> None:
    """List stored deletion tombstones."""
    if status not in (None, "pending", "active", "restored", "cancelled"):
        raise typer.BadParameter(
            "Use pending, active, restored, or cancelled", param_hint="--status"
        )
    with _practice(data_dir) as service:
        tombstones = service.practice_store.list_tombstones(status=status)
    _emit_records(tombstones)


@tombstone_app.command("restore")
def restore_tombstone(
    tombstone_id: TombstoneId,
    reason: Annotated[str, typer.Option(help="Audit reason for allowing future ingestion.")],
    requeue_watcher: Annotated[
        bool, typer.Option("--requeue-watcher", help="Requeue eligible watcher captures.")
    ] = False,
    data_dir: DataDir = None,
) -> None:
    """Allow future ingestion for a tombstoned run."""
    with _practice(data_dir) as service:
        report = service.restore_tombstone(
            tombstone_id, reason=reason, requeue_watcher=requeue_watcher
        )
    _emit_record(report)


def progression(
    comparability_key: ComparabilityKey,
    player_id: Player = "local_player",
    data_dir: DataDir = None,
) -> None:
    """Show practice progression for a player and comparability key."""
    with _practice(data_dir) as service:
        report = service.get_progression(player_id, comparability_key)
    _emit_record(report)


@cohort_app.command("show")
def show_cohort(hypothesis_id: HypothesisId, data_dir: DataDir = None) -> None:
    """Show the current cohort and its verification checkpoint."""
    with _practice(data_dir, missing_code="HYPOTHESIS_NOT_FOUND") as service:
        service.run_store.load_hypothesis(hypothesis_id)
        result = service.cohorts.get_cohort(hypothesis_id)
    _emit_record(result)


@cohort_app.command("start")
def start_cohort(
    hypothesis_id: HypothesisId, session_id: CohortSession = None, data_dir: DataDir = None
) -> None:
    """Start testing a hypothesis, optionally in a practice session."""
    with _practice(data_dir, missing_code="HYPOTHESIS_NOT_FOUND") as service:
        result = service.cohorts.start_testing(hypothesis_id, session_id=session_id)
    _emit_record(result)


@cohort_app.command("continue")
def continue_cohort(
    hypothesis_id: HypothesisId, session_id: CohortSession = None, data_dir: DataDir = None
) -> None:
    """Continue an eligible hypothesis in a practice session."""
    with _practice(data_dir, missing_code="HYPOTHESIS_NOT_FOUND") as service:
        result = service.cohorts.continue_testing(hypothesis_id, session_id=session_id)
    _emit_record(result)


@cohort_app.command("focus")
def focus_cohort(
    hypothesis_id: HypothesisId,
    session_id: CohortSession = None,
    map_uid: Annotated[str | None, typer.Option(help="Map UID to focus on.")] = None,
    data_dir: DataDir = None,
) -> None:
    """Set the practice session or map focus for a hypothesis."""
    with _practice(data_dir, missing_code="HYPOTHESIS_NOT_FOUND") as service:
        result = service.cohorts.focus_cohort(hypothesis_id, session_id, map_uid=map_uid)
    _emit_record(result)


@cohort_app.command("add-session")
def add_cohort_session(
    hypothesis_id: HypothesisId, session_id: SessionId, data_dir: DataDir = None
) -> None:
    """Add a practice session to the testing cohort."""
    with _practice(data_dir, missing_code="HYPOTHESIS_NOT_FOUND") as service:
        result = service.cohorts.add_session_to_cohort(hypothesis_id, session_id)
    _emit_record(result)


@cohort_app.command("remove-session")
def remove_cohort_session(
    hypothesis_id: HypothesisId, session_id: SessionId, data_dir: DataDir = None
) -> None:
    """Remove a practice session from the cohort."""
    with _practice(data_dir, missing_code="HYPOTHESIS_NOT_FOUND") as service:
        result = service.cohorts.remove_session_from_cohort(hypothesis_id, session_id)
    _emit_record(result)


@cohort_app.command("stage")
def stage_cohort_run(
    hypothesis_id: HypothesisId,
    run_id: RunId,
    reason: Annotated[str | None, typer.Option(help="Reason for staging the run.")] = None,
    data_dir: DataDir = None,
) -> None:
    """Include a run in the staged cohort."""
    with _practice(data_dir, missing_code="HYPOTHESIS_OR_RUN_NOT_FOUND") as service:
        result = service.cohorts.stage_cohort_run(hypothesis_id, run_id, reason=reason)
    _emit_record(result)


@cohort_app.command("exclude")
def exclude_cohort_run(
    hypothesis_id: HypothesisId,
    run_id: RunId,
    reason: Annotated[str | None, typer.Option(help="Reason for excluding the run.")] = None,
    data_dir: DataDir = None,
) -> None:
    """Exclude a run from this hypothesis cohort."""
    with _practice(data_dir, missing_code="HYPOTHESIS_OR_RUN_NOT_FOUND") as service:
        result = service.cohorts.exclude_cohort_run(hypothesis_id, run_id, reason=reason)
    _emit_record(result)


@cohort_app.command("staged-runs")
def list_staged_runs(hypothesis_id: HypothesisId, data_dir: DataDir = None) -> None:
    """List the run IDs that staged verification would use."""
    with _practice(data_dir, missing_code="HYPOTHESIS_NOT_FOUND") as service:
        result = service.cohorts.list_staged_cohort_runs(hypothesis_id)
    typer.echo(json.dumps(result, indent=2))


@cohort_app.command("reset")
def reset_cohort(
    hypothesis_id: HypothesisId,
    yes: Annotated[bool, typer.Option("--yes", help="Confirm clearing the staged cohort.")] = False,
    data_dir: DataDir = None,
) -> None:
    """Reset an eligible hypothesis and clear its staged cohort."""
    if not yes:
        raise typer.BadParameter("Resetting a cohort requires --yes.")
    with _practice(data_dir, missing_code="HYPOTHESIS_NOT_FOUND") as service:
        result = service.cohorts.reset_cohort(hypothesis_id)
    _emit_record(result)


@cohort_app.command("acknowledge")
def acknowledge_cohort(
    hypothesis_id: HypothesisId,
    note: Annotated[str | None, typer.Option(help="Record the reason for acknowledgement.")] = None,
    data_dir: DataDir = None,
) -> None:
    """Acknowledge a terminal verdict after a verification interruption."""
    with _practice(data_dir, missing_code="HYPOTHESIS_NOT_FOUND") as service:
        result = service.cohorts.acknowledge_terminal_cohort(hypothesis_id, decision_note=note)
    _emit_record(result)


def verify_staged_cli(
    hypothesis_id: str, data_dir: Path | None, *, only_session_id: str | None = None
) -> None:
    """Verify a testing hypothesis using the current staged practice cohort."""
    with _practice(data_dir, missing_code="HYPOTHESIS_NOT_FOUND") as service:
        report = service.cohorts.verify_staged_cohort(
            hypothesis_id, only_session_id=only_session_id
        )
    _emit_record(report)


def register_practice_commands(app: typer.Typer) -> None:
    app.add_typer(session_app, name="session")
    app.add_typer(run_app, name="run")
    app.add_typer(cohort_app, name="cohort")
    app.add_typer(tombstone_app, name="tombstone")
    app.command("progression")(progression)
