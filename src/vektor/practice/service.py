"""Operator workflows over canonical runs and practice state."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC
from typing import TYPE_CHECKING

from vektor.practice.cohorts import CohortService
from vektor.practice.deletions import DeletionService
from vektor.practice.models import (
    CurationRecord,
    PracticeSessionRecord,
    ProgressionReport,
    ProgressionRun,
    SessionConflictError,
    SessionRunRecord,
)
from vektor.practice.tombstones import (
    assert_runs_not_deleting,
    lifecycle_operation_lock,
    list_pending_delete_run_ids,
)

if TYPE_CHECKING:
    from vektor.core.schema import CanonicalRun


class PracticeService(DeletionService):
    """Coordinate practice mutations with Slice 1 lifecycle fences."""

    @property
    def cohorts(self) -> CohortService:
        return CohortService(
            self.base_dir, self.run_store, self.practice_store, self._on_store_mutated,
        )

    def _reconcile_cohorts(self) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
        return self.cohorts.reconcile_cohorts()

    def start_session(
        self,
        player_id: str,
        comparability_key: str,
        *,
        title: str | None = None,
        notes: str | None = None,
        close_existing: bool = True,
        focus_hypothesis_id: str | None = None,
    ) -> PracticeSessionRecord:
        with lifecycle_operation_lock(self.base_dir):
            focus = None
            if focus_hypothesis_id is not None:
                hypothesis = self.run_store.load_hypothesis(focus_hypothesis_id)
                if hypothesis.comparability_key != comparability_key:
                    raise SessionConflictError("Hypothesis and session use different comparability")
                assert_runs_not_deleting(
                    self.base_dir, [*hypothesis.baseline_run_ids, *hypothesis.followup_run_ids]
                )
                baseline = self.run_store.load_run(hypothesis.baseline_run_ids[0])
                if baseline.player_id != player_id:
                    raise SessionConflictError("Hypothesis and session belong to different players")
                focus = (focus_hypothesis_id, baseline.context.map_or_seed)
            session = self.practice_store.create_session(
                player_id, comparability_key, title if title is not None else "Practice session",
                notes=notes, close_existing=close_existing, focus=focus,
            )
        self._notify()
        return session

    def close_session(self, session_id: str) -> PracticeSessionRecord:
        with lifecycle_operation_lock(self.base_dir):
            session = self.practice_store.close_session(session_id)
        self._notify()
        return session

    def rename_session(self, session_id: str, title: str) -> PracticeSessionRecord:
        with lifecycle_operation_lock(self.base_dir):
            session = self.practice_store.rename_session(session_id, title)
        self._notify()
        return session

    def split_session(
        self, session_id: str, run_ids: Sequence[str], *, title: str, notes: str | None = None
    ) -> PracticeSessionRecord:
        with lifecycle_operation_lock(self.base_dir):
            assert_runs_not_deleting(self.base_dir, run_ids)
            session = self.practice_store.split_session(
                session_id, run_ids, title=title, notes=notes
            )
        self._notify()
        return session

    def assign_run_to_session(self, run_id: str, session_id: str) -> SessionRunRecord:
        with lifecycle_operation_lock(self.base_dir):
            assert_runs_not_deleting(self.base_dir, [run_id])
            run = self.run_store.load_run(run_id)
            session = self.practice_store.get_session(session_id)
            if session.player_id != run.player_id:
                raise SessionConflictError("Run and session belong to different players")
            membership = self.practice_store.assign_run_to_session(
                run_id, session_id, run.context.comparability_key()
            )
        self._notify()
        return membership

    def record_ingested_run(self, run_id: str) -> SessionRunRecord | None:
        with lifecycle_operation_lock(self.base_dir):
            if run_id in self._hidden_run_ids():
                return None
            try:
                run = self.run_store.load_run(run_id)
            except KeyError:
                # Deletion may have completed after the watcher committed the ingest.
                return None
            if run.context.is_reference:
                return None
            if (current := self.practice_store.get_run_session(run_id)) is not None:
                return current
            key = run.context.comparability_key()
            sessions = self.practice_store.list_sessions(
                player_id=run.player_id, comparability_key=key, status="open"
            )
            if not sessions:
                return None
            membership = self.practice_store.assign_run_to_session(
                run_id, sessions[0].session_id, key, assigned_by="auto"
            )
        self._notify()
        return membership

    def _hidden_run_ids(self) -> set[str]:
        return (
            list_pending_delete_run_ids(self.base_dir)
            | self.practice_store.list_excluded_run_ids()
        )

    def _progression_runs(self, player_id: str, comparability_key: str) -> list[CanonicalRun]:
        runs = self.run_store.list_runs(
            player_id=player_id, comparability_key=comparability_key, is_reference=False
        )
        hidden = self._hidden_run_ids()
        return sorted(
            (run for run in runs if run.run_id not in hidden),
            key=lambda run: (
                run.created_at.replace(tzinfo=UTC) if run.created_at.tzinfo is None
                else run.created_at,
                run.run_id,
            ),
        )

    def backfill_unassigned_runs(
        self, player_id: str, comparability_key: str, *, title: str = "Imported practice"
    ) -> PracticeSessionRecord | None:
        with lifecycle_operation_lock(self.base_dir):
            runs = self._progression_runs(player_id, comparability_key)
            session = self.practice_store.backfill_session(
                player_id, comparability_key, title, [run.run_id for run in runs]
            )
        if session is not None:
            self._notify()
        return session

    def exclude_run(
        self, run_id: str, *, reason: str | None = None, notes: str | None = None
    ) -> CurationRecord:
        with lifecycle_operation_lock(self.base_dir):
            assert_runs_not_deleting(self.base_dir, [run_id])
            self.run_store.load_run(run_id)
            record = self.practice_store.set_curation(
                run_id, "excluded", reason=reason, notes=notes
            )
        self._notify()
        return record

    def restore_run(self, run_id: str) -> CurationRecord:
        with lifecycle_operation_lock(self.base_dir):
            assert_runs_not_deleting(self.base_dir, [run_id])
            self.run_store.load_run(run_id)
            record = self.practice_store.set_curation(run_id, "active")
        self._notify()
        return record

    def set_run_reference(self, run_id: str, is_reference: bool) -> CanonicalRun:
        from vektor.practice.narration import assert_practice_runs_eligible

        with lifecycle_operation_lock(self.base_dir):
            assert_practice_runs_eligible(self.base_dir, [run_id])
            run = self.run_store.set_run_reference(run_id, is_reference)
        self._notify()
        return run

    def get_progression(self, player_id: str, comparability_key: str) -> ProgressionReport:
        sessions = self.practice_store.list_sessions(
            player_id=player_id, comparability_key=comparability_key
        )
        membership = self.practice_store.session_memberships(comparability_key)
        best: float | None = None
        points: list[ProgressionRun] = []
        for run in self._progression_runs(player_id, comparability_key):
            if not (run.outcome.completed and run.outcome.valid_run):
                continue
            total = run.outcome.total_time_ms
            best = total if best is None else min(best, total)
            points.append(ProgressionRun(
                run_id=run.run_id, session_id=membership.get(run.run_id),
                created_at=run.created_at, total_time_ms=total, best_so_far_ms=best,
            ))
        return ProgressionReport(
            player_id=player_id, comparability_key=comparability_key,
            sessions=tuple(sessions), runs=tuple(points), best_time_ms=best,
        )
