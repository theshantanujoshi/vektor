"""Multi-session hypothesis cohorts and their cross-database checkpoints."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Json

from vektor.core.schema import CoachingHypothesis, HypothesisStatus
from vektor.practice.models import SessionConflictError
from vektor.practice.tombstones import (
    RunLifecycleEligibilityError,
    RunPendingDeletionError,
    assert_runs_not_deleting,
    lifecycle_operation_lock,
)

if TYPE_CHECKING:
    from vektor.alignment.track_geometry import TrackGeometry
    from vektor.core.schema import CanonicalRun
    from vektor.practice.db import PracticeStore
    from vektor.storage.store import LocalRunStore

CohortSyncState = Literal[
    "in_sync", "pending_testing", "pending_verification", "verdict_saved", "ambiguous_verdict"
]
CohortSessionRole = Literal["origin", "testing", "verification"]
CohortRunState = Literal["included", "excluded"]

_RETRYABLE = {
    HypothesisStatus.PROPOSED,
    HypothesisStatus.NOT_EXECUTED,
    HypothesisStatus.INCONCLUSIVE,
}
_FINAL = {HypothesisStatus.SUPPORTED, HypothesisStatus.REFUTED}
_VERDICTS = _FINAL | {HypothesisStatus.NOT_EXECUTED, HypothesisStatus.INCONCLUSIVE}


def _now() -> str:
    return datetime.now(UTC).isoformat()


class CohortEligibilityError(RunLifecycleEligibilityError):
    """The requested operation conflicts with the hypothesis or cohort state."""


class HypothesisCohortRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    hypothesis_id: str
    comparability_key: str
    status_sync: CohortSyncState
    pre_verify_status: HypothesisStatus | None
    verification_nonce: str | None
    verification_followup_ids_json: Json[tuple[str, ...]]
    expected_verdict_status: HypothesisStatus | None
    observed_terminal_status: HypothesisStatus | None
    target_status: HypothesisStatus | None
    focus_session_id: str | None
    focused_map_uid: str | None
    started_testing_at: str | None
    last_verified_at: str | None
    completed_at: str | None
    acknowledged_at: str | None
    acknowledge_note: str | None
    last_error: str | None
    created_at: str
    updated_at: str


class CohortSummary(HypothesisCohortRecord):
    hypothesis_status: HypothesisStatus
    session_ids: tuple[str, ...]


class CohortRunOverride(BaseModel):
    model_config = ConfigDict(frozen=True)

    hypothesis_id: str
    run_id: str
    state: CohortRunState
    reason: str | None
    updated_at: str


class CohortVerificationOutcome(BaseModel):
    model_config = ConfigDict(frozen=True)

    hypothesis_id: str
    updated_hypothesis: CoachingHypothesis
    status_sync: Literal["in_sync"] = "in_sync"
    staged_run_ids: tuple[str, ...]


class CohortStore:
    """Persist cohorts in the existing PracticeStore transaction boundary."""

    def __init__(self, practice_store: PracticeStore) -> None:
        self.practice_store = practice_store

    def upsert_cohort(self, hypothesis_id: str, comparability_key: str) -> HypothesisCohortRecord:
        with self.practice_store.write() as conn:
            return self._upsert_cohort(conn, hypothesis_id, comparability_key)

    @staticmethod
    def _upsert_cohort(
        conn: sqlite3.Connection, hypothesis_id: str, comparability_key: str
    ) -> HypothesisCohortRecord:
        now = _now()
        row = conn.execute(
            """
            INSERT INTO hypothesis_cohorts (hypothesis_id, comparability_key, created_at,
                                            updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (hypothesis_id) DO UPDATE SET updated_at = excluded.updated_at
            WHERE comparability_key = excluded.comparability_key
            RETURNING *
            """,
            (hypothesis_id, comparability_key, now, now),
        ).fetchone()
        if row is None:
            raise CohortEligibilityError(
                "HYPOTHESIS_STATE_CHANGED", detail="The hypothesis comparability group changed"
            )
        return HypothesisCohortRecord.model_validate(dict(row))

    @classmethod
    def attach_focused_session(
        cls,
        conn: sqlite3.Connection,
        hypothesis_id: str,
        comparability_key: str,
        session_id: str,
        map_uid: str,
    ) -> None:
        cohort = cls._upsert_cohort(conn, hypothesis_id, comparability_key)
        if cohort.status_sync != "in_sync":
            raise CohortEligibilityError(
                "COHORT_SYNC_REQUIRED", detail="Resolve the cohort checkpoint before changing focus"
            )
        cls._add_session(conn, hypothesis_id, session_id, "testing")
        cls._focus(conn, hypothesis_id, session_id, map_uid)

    def get_cohort(self, hypothesis_id: str) -> HypothesisCohortRecord | None:
        with self.practice_store.read() as conn:
            row = conn.execute(
                "SELECT * FROM hypothesis_cohorts WHERE hypothesis_id = ?", (hypothesis_id,)
            ).fetchone()
            return HypothesisCohortRecord.model_validate(dict(row)) if row is not None else None

    def list_cohorts(self, *, comparability_key: str | None = None) -> list[HypothesisCohortRecord]:
        with self.practice_store.read() as conn:
            rows = conn.execute(
                """
                SELECT * FROM hypothesis_cohorts
                WHERE (? IS NULL OR comparability_key = ?)
                ORDER BY updated_at DESC, hypothesis_id
                """,
                (comparability_key, comparability_key),
            )
            return [HypothesisCohortRecord.model_validate(dict(row)) for row in rows]

    def unreconciled_ids(self) -> list[str]:
        with self.practice_store.read() as conn:
            return [
                row[0]
                for row in conn.execute(
                    "SELECT hypothesis_id FROM hypothesis_cohorts WHERE status_sync != 'in_sync'"
                    " ORDER BY updated_at, hypothesis_id"
                )
            ]

    @staticmethod
    def _add_session(
        conn: sqlite3.Connection, hypothesis_id: str, session_id: str, role: CohortSessionRole
    ) -> None:
        conn.execute(
            """
            INSERT INTO hypothesis_cohort_sessions (hypothesis_id, session_id, role, added_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (hypothesis_id, session_id) DO NOTHING
            """,
            (hypothesis_id, session_id, role, _now()),
        )

    def add_session_to_cohort(
        self, hypothesis_id: str, session_id: str, *, role: CohortSessionRole = "testing"
    ) -> HypothesisCohortRecord:
        with self.practice_store.write() as conn:
            self._add_session(conn, hypothesis_id, session_id, role)
            return self._update(conn, hypothesis_id)

    def remove_session_from_cohort(
        self, hypothesis_id: str, session_id: str
    ) -> HypothesisCohortRecord:
        with self.practice_store.write() as conn:
            conn.execute(
                """
                DELETE FROM hypothesis_cohort_sessions WHERE hypothesis_id = ? AND session_id = ?
                """,
                (hypothesis_id, session_id),
            )
            conn.execute(
                """
                UPDATE hypothesis_cohorts SET focused_map_uid = NULL, focus_session_id = NULL
                WHERE hypothesis_id = ? AND focus_session_id = ?
                """,
                (hypothesis_id, session_id),
            )
            return self._update(conn, hypothesis_id)

    def list_cohort_session_ids(self, hypothesis_id: str) -> list[str]:
        with self.practice_store.read() as conn:
            return [
                row[0]
                for row in conn.execute(
                    """
                    SELECT cs.session_id FROM hypothesis_cohort_sessions cs
                    JOIN practice_sessions ps ON ps.session_id = cs.session_id
                    WHERE cs.hypothesis_id = ? ORDER BY ps.started_at, cs.session_id
                    """,
                    (hypothesis_id,),
                )
            ]

    def set_cohort_run_override(
        self, hypothesis_id: str, run_id: str, state: CohortRunState, *, reason: str | None = None
    ) -> HypothesisCohortRecord:
        with self.practice_store.write() as conn:
            conn.execute(
                """
                INSERT INTO hypothesis_cohort_runs
                    (hypothesis_id, run_id, state, reason, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (hypothesis_id, run_id) DO UPDATE SET state = excluded.state,
                    reason = excluded.reason, updated_at = excluded.updated_at
                """,
                (hypothesis_id, run_id, state, reason, _now()),
            )
            return self._update(conn, hypothesis_id)

    def clear_cohort_run_override(self, hypothesis_id: str, run_id: str) -> None:
        with self.practice_store.write() as conn:
            conn.execute(
                "DELETE FROM hypothesis_cohort_runs WHERE hypothesis_id = ? AND run_id = ?",
                (hypothesis_id, run_id),
            )
            self._update(conn, hypothesis_id)

    def list_cohort_run_overrides(self, hypothesis_id: str) -> list[CohortRunOverride]:
        with self.practice_store.read() as conn:
            rows = conn.execute(
                "SELECT * FROM hypothesis_cohort_runs WHERE hypothesis_id = ? ORDER BY run_id",
                (hypothesis_id,),
            )
            return [CohortRunOverride.model_validate(dict(row)) for row in rows]

    def candidate_runs(
        self, hypothesis_id: str, *, only_session_id: str | None = None
    ) -> list[tuple[str, str | None]]:
        with self.practice_store.read() as conn:
            rows = conn.execute(
                """
                WITH candidates(run_id) AS (
                    SELECT sr.run_id FROM session_runs sr
                    JOIN hypothesis_cohort_sessions cs ON cs.session_id = sr.session_id
                    WHERE cs.hypothesis_id = :hypothesis_id
                    UNION
                    SELECT run_id FROM hypothesis_cohort_runs
                    WHERE hypothesis_id = :hypothesis_id AND state = 'included'
                )
                SELECT c.run_id, ps.started_at FROM candidates c
                LEFT JOIN session_runs sr ON sr.run_id = c.run_id
                LEFT JOIN hypothesis_cohort_sessions cs
                    ON cs.session_id = sr.session_id AND cs.hypothesis_id = :hypothesis_id
                LEFT JOIN practice_sessions ps ON ps.session_id = cs.session_id
                LEFT JOIN hypothesis_cohort_runs cr
                    ON cr.run_id = c.run_id AND cr.hypothesis_id = :hypothesis_id
                LEFT JOIN run_curations rc ON rc.run_id = c.run_id
                LEFT JOIN pending_deletes pd ON pd.run_id = c.run_id
                WHERE cr.state IS NOT 'excluded'
                    AND (:only_session_id IS NULL OR cs.session_id = :only_session_id)
                    AND rc.curation_status IS NOT 'excluded'
                    AND rc.curation_status IS NOT 'deleting' AND pd.run_id IS NULL
                """,
                {"hypothesis_id": hypothesis_id, "only_session_id": only_session_id},
            )
            return [(row["run_id"], row["started_at"]) for row in rows]

    @staticmethod
    def _update(
        conn: sqlite3.Connection, hypothesis_id: str, **fields: str | None
    ) -> HypothesisCohortRecord:
        if fields.keys() - HypothesisCohortRecord.model_fields.keys():
            raise ValueError("Invalid cohort field")
        fields["updated_at"] = _now()
        assignments = ", ".join(f"{field} = ?" for field in fields)
        row = conn.execute(
            f"UPDATE hypothesis_cohorts SET {assignments} WHERE hypothesis_id = ? RETURNING *",
            (*fields.values(), hypothesis_id),
        ).fetchone()
        if row is None:
            raise KeyError(f"No cohort for hypothesis '{hypothesis_id}'")
        return HypothesisCohortRecord.model_validate(dict(row))

    def set_cohort_sync_state(
        self,
        hypothesis_id: str,
        status_sync: CohortSyncState,
        *,
        expected_state: CohortSyncState | None = None,
        nonce: str | None = None,
        session_id: str | None = None,
        role: CohortSessionRole = "testing",
        clear_membership: bool = False,
        **fields: str | None,
    ) -> HypothesisCohortRecord:
        with self.practice_store.write() as conn:
            current = conn.execute(
                "SELECT status_sync, verification_nonce FROM hypothesis_cohorts"
                " WHERE hypothesis_id = ?",
                (hypothesis_id,),
            ).fetchone()
            if current is None:
                raise KeyError(f"No cohort for hypothesis '{hypothesis_id}'")
            if (expected_state is not None and current["status_sync"] != expected_state) or (
                nonce is not None and current["verification_nonce"] != nonce
            ):
                raise CohortEligibilityError(
                    "COHORT_SYNC_CHANGED", detail="The cohort checkpoint changed"
                )
            if session_id is not None:
                self._add_session(conn, hypothesis_id, session_id, role)
            if clear_membership:
                conn.execute(
                    "DELETE FROM hypothesis_cohort_sessions WHERE hypothesis_id = ?",
                    (hypothesis_id,),
                )
                conn.execute(
                    "DELETE FROM hypothesis_cohort_runs WHERE hypothesis_id = ?", (hypothesis_id,)
                )
            return self._update(conn, hypothesis_id, status_sync=status_sync, **fields)

    def focus_cohort(
        self, hypothesis_id: str, session_id: str | None, map_uid: str | None
    ) -> HypothesisCohortRecord:
        with self.practice_store.write() as conn:
            return self._focus(conn, hypothesis_id, session_id, map_uid)

    @classmethod
    def _focus(
        cls,
        conn: sqlite3.Connection,
        hypothesis_id: str,
        session_id: str | None,
        map_uid: str | None,
    ) -> HypothesisCohortRecord:
        if map_uid is not None:
            conn.execute(
                """
                UPDATE hypothesis_cohorts
                SET focused_map_uid = NULL, focus_session_id = NULL, updated_at = ?
                WHERE focused_map_uid = ? AND hypothesis_id != ?
                """,
                (_now(), map_uid, hypothesis_id),
            )
        return cls._update(
            conn, hypothesis_id, focus_session_id=session_id, focused_map_uid=map_uid
        )


class CohortService:
    """Coordinate cohort membership and verification under the lifecycle lock."""

    def __init__(
        self,
        base_dir: Path | str,
        run_store: LocalRunStore,
        practice_store: PracticeStore,
        on_store_mutated: Callable[[], None] | None = None,
    ) -> None:
        self.base_dir = Path(base_dir).resolve()
        self.run_store = run_store
        self.store = CohortStore(practice_store)
        self._on_store_mutated = on_store_mutated

    def _notify(self) -> None:
        if self._on_store_mutated is not None:
            self._on_store_mutated()

    def _summary(
        self, cohort: HypothesisCohortRecord, hypothesis: CoachingHypothesis
    ) -> CohortSummary:
        return CohortSummary(
            **cohort.model_dump(round_trip=True),
            hypothesis_status=hypothesis.status,
            session_ids=tuple(self.store.list_cohort_session_ids(cohort.hypothesis_id)),
        )

    def get_cohort(self, hypothesis_id: str) -> CohortSummary | None:
        cohort = self.store.get_cohort(hypothesis_id)
        if cohort is None:
            return None
        return self._summary(cohort, self.run_store.load_hypothesis(hypothesis_id))

    def list_cohorts(self, *, comparability_key: str | None = None) -> list[CohortSummary]:
        summaries = []
        for cohort in self.store.list_cohorts(comparability_key=comparability_key):
            try:
                hypothesis = self.run_store.load_hypothesis(cohort.hypothesis_id)
            except KeyError:
                # Direct canonical deletion can remove the hypothesis independently.
                continue
            summaries.append(self._summary(cohort, hypothesis))
        return summaries

    def _editable_cohort(
        self, hypothesis: CoachingHypothesis, *, create: bool = False
    ) -> HypothesisCohortRecord:
        hypothesis_id = hypothesis.hypothesis_id
        cohort = self.store.get_cohort(hypothesis_id)
        if cohort is None:
            if create:
                return self.store.upsert_cohort(hypothesis_id, hypothesis.comparability_key)
            raise CohortEligibilityError("COHORT_NOT_FOUND", detail="Create a cohort first")
        if cohort.comparability_key != hypothesis.comparability_key:
            raise CohortEligibilityError(
                "HYPOTHESIS_STATE_CHANGED", detail="The hypothesis comparability group changed"
            )
        if cohort.status_sync != "in_sync":
            raise CohortEligibilityError(
                "COHORT_SYNC_PENDING", detail=f"The cohort is {cohort.status_sync}"
            )
        return cohort

    def _validate_session(self, hypothesis: CoachingHypothesis, session_id: str) -> None:
        session = self.store.practice_store.get_session(session_id)
        if session.comparability_key != hypothesis.comparability_key:
            raise SessionConflictError("Session and hypothesis belong to different groups")

    def start_testing(self, hypothesis_id: str, *, session_id: str | None = None) -> CohortSummary:
        return self._start_testing(hypothesis_id, session_id, "origin")

    def continue_testing(
        self, hypothesis_id: str, *, session_id: str | None = None
    ) -> CohortSummary:
        return self._start_testing(hypothesis_id, session_id, "testing")

    def _start_testing(
        self, hypothesis_id: str, session_id: str | None, role: CohortSessionRole
    ) -> CohortSummary:
        with lifecycle_operation_lock(self.base_dir):
            hypothesis = self.run_store.load_hypothesis(hypothesis_id)
            if hypothesis.status not in _RETRYABLE:
                raise CohortEligibilityError(
                    "HYPOTHESIS_NOT_RETRYABLE",
                    detail=f"Cannot start testing from {hypothesis.status.value}",
                )
            if session_id is not None:
                self._validate_session(hypothesis, session_id)
            assert_runs_not_deleting(
                self.base_dir, [*hypothesis.baseline_run_ids, *hypothesis.followup_run_ids]
            )
            self._editable_cohort(hypothesis, create=True)
            pending = self.store.set_cohort_sync_state(
                hypothesis_id,
                "pending_testing",
                expected_state="in_sync",
                session_id=session_id,
                role=role,
                target_status=HypothesisStatus.TESTING,
                last_error=None,
            )
            summary = self._complete_transition(pending, hypothesis)
        self._notify()
        return summary

    def reset_cohort(self, hypothesis_id: str) -> CohortSummary:
        with lifecycle_operation_lock(self.base_dir):
            hypothesis = self.run_store.load_hypothesis(hypothesis_id)
            if hypothesis.status in _FINAL:
                raise CohortEligibilityError(
                    "HYPOTHESIS_VERDICT_FINAL",
                    detail=f"Cannot reset a {hypothesis.status.value} hypothesis",
                )
            self._editable_cohort(hypothesis)
            pending = self.store.set_cohort_sync_state(
                hypothesis_id,
                "pending_testing",
                expected_state="in_sync",
                target_status=HypothesisStatus.PROPOSED,
                last_error=None,
            )
            summary = self._complete_transition(pending, hypothesis)
        self._notify()
        return summary

    def _complete_transition(
        self, pending: HypothesisCohortRecord, hypothesis: CoachingHypothesis
    ) -> CohortSummary:
        target = pending.target_status
        if target == HypothesisStatus.TESTING:
            allowed = _RETRYABLE
            fields = {"started_testing_at": _now()}
        elif target == HypothesisStatus.PROPOSED:
            allowed = _RETRYABLE | {HypothesisStatus.TESTING}
            fields = {
                "started_testing_at": None,
                "focus_session_id": None,
                "focused_map_uid": None,
            }
        else:
            raise CohortEligibilityError(
                "COHORT_SYNC_CHANGED", detail="Invalid pending cohort target status"
            )
        if hypothesis.status != target:
            hypothesis = self.run_store.transition_hypothesis_status(
                pending.hypothesis_id, target, allowed_from=allowed
            )
        record = self.store.set_cohort_sync_state(
            pending.hypothesis_id,
            "in_sync",
            expected_state="pending_testing",
            target_status=None,
            last_error=None,
            clear_membership=target == HypothesisStatus.PROPOSED,
            **fields,
        )
        return self._summary(record, hypothesis)

    def add_session_to_cohort(
        self, hypothesis_id: str, session_id: str, *, role: CohortSessionRole = "testing"
    ) -> CohortSummary:
        if role not in {"origin", "testing", "verification"}:
            raise ValueError(f"Invalid cohort session role '{role}'")
        with lifecycle_operation_lock(self.base_dir):
            hypothesis = self.run_store.load_hypothesis(hypothesis_id)
            self._validate_session(hypothesis, session_id)
            self._editable_cohort(hypothesis, create=True)
            cohort = self.store.add_session_to_cohort(hypothesis_id, session_id, role=role)
            summary = self._summary(cohort, hypothesis)
        self._notify()
        return summary

    def remove_session_from_cohort(self, hypothesis_id: str, session_id: str) -> CohortSummary:
        with lifecycle_operation_lock(self.base_dir):
            hypothesis = self.run_store.load_hypothesis(hypothesis_id)
            self._editable_cohort(hypothesis)
            cohort = self.store.remove_session_from_cohort(hypothesis_id, session_id)
            summary = self._summary(cohort, hypothesis)
        self._notify()
        return summary

    def focus_cohort(
        self, hypothesis_id: str, session_id: str | None = None, *, map_uid: str | None = None
    ) -> CohortSummary:
        with lifecycle_operation_lock(self.base_dir):
            hypothesis = self.run_store.load_hypothesis(hypothesis_id)
            assert_runs_not_deleting(
                self.base_dir, [*hypothesis.baseline_run_ids, *hypothesis.followup_run_ids]
            )
            self._editable_cohort(hypothesis)
            if session_id is not None and session_id not in self.store.list_cohort_session_ids(
                hypothesis_id
            ):
                raise SessionConflictError("The focus session must belong to the cohort")
            if session_id is not None and map_uid is None:
                baseline = self.run_store.load_run(hypothesis.baseline_run_ids[0])
                map_uid = baseline.context.map_or_seed
            cohort = self.store.focus_cohort(hypothesis_id, session_id, map_uid)
            summary = self._summary(cohort, hypothesis)
        self._notify()
        return summary

    @staticmethod
    def _is_followup(hypothesis: CoachingHypothesis, run: CanonicalRun) -> bool:
        return (
            run.run_id not in hypothesis.baseline_run_ids
            and run.context.comparability_key() == hypothesis.comparability_key
            and not run.context.is_reference
        )

    def stage_cohort_run(
        self, hypothesis_id: str, run_id: str, *, reason: str | None = None
    ) -> CohortSummary:
        return self._set_run_override(hypothesis_id, run_id, "included", reason)

    def exclude_cohort_run(
        self, hypothesis_id: str, run_id: str, *, reason: str | None = None
    ) -> CohortSummary:
        return self._set_run_override(hypothesis_id, run_id, "excluded", reason)

    def _set_run_override(
        self, hypothesis_id: str, run_id: str, state: CohortRunState, reason: str | None
    ) -> CohortSummary:
        with lifecycle_operation_lock(self.base_dir):
            hypothesis = self.run_store.load_hypothesis(hypothesis_id)
            assert_runs_not_deleting(self.base_dir, [run_id])
            run = self.run_store.load_run(run_id)
            if state == "included" and run_id in self.store.practice_store.list_excluded_run_ids():
                from vektor.pipeline import RunExcludedError

                raise RunExcludedError(run_id, f"Run '{run_id}' is excluded from verification")
            if not self._is_followup(hypothesis, run):
                raise CohortEligibilityError(
                    "COHORT_CANDIDATE_INELIGIBLE",
                    [run_id],
                    f"Run '{run_id}' is ineligible for the cohort",
                )
            self._editable_cohort(hypothesis, create=True)
            cohort = self.store.set_cohort_run_override(hypothesis_id, run_id, state, reason=reason)
            summary = self._summary(cohort, hypothesis)
        self._notify()
        return summary

    def _staged_run_ids(
        self, hypothesis: CoachingHypothesis, *, strict: bool = False,
        only_session_id: str | None = None,
    ) -> list[str]:
        if (
            only_session_id is not None
            and only_session_id not in self.store.list_cohort_session_ids(hypothesis.hypothesis_id)
        ):
            raise SessionConflictError("The selected session must belong to the cohort")
        ordering = []
        for run_id, session_start in self.store.candidate_runs(
            hypothesis.hypothesis_id, only_session_id=only_session_id
        ):
            if run_id in hypothesis.baseline_run_ids:
                continue
            try:
                run = self.run_store.load_run(run_id)
            except KeyError:
                if strict:
                    raise
                continue
            if self._is_followup(hypothesis, run):
                ordering.append(
                    (session_start is None, session_start or "", run.created_at, run_id)
                )
        return [item[-1] for item in sorted(ordering)]

    def list_staged_cohort_runs(self, hypothesis_id: str) -> list[str]:
        return self._staged_run_ids(self.run_store.load_hypothesis(hypothesis_id))

    def verify_staged_cohort(
        self, hypothesis_id: str, *, track_geometry: TrackGeometry | None = None,
        only_session_id: str | None = None,
    ) -> CohortVerificationOutcome:
        from vektor import pipeline

        with lifecycle_operation_lock(self.base_dir):
            hypothesis = self.run_store.load_hypothesis(hypothesis_id)
            if hypothesis.status != HypothesisStatus.TESTING:
                raise CohortEligibilityError(
                    "HYPOTHESIS_NOT_TESTING", detail="Staged verification requires TESTING status"
                )
            self._editable_cohort(hypothesis)
            staged_ids = self._staged_run_ids(
                hypothesis, strict=True, only_session_id=only_session_id,
            )
            if not staged_ids:
                raise CohortEligibilityError("NO_STAGED_RUNS", detail="No eligible staged runs")
            assert_runs_not_deleting(self.base_dir, [*hypothesis.baseline_run_ids, *staged_ids])
            nonce = uuid4().hex
            self.store.set_cohort_sync_state(
                hypothesis_id,
                "pending_verification",
                expected_state="in_sync",
                pre_verify_status=hypothesis.status,
                verification_nonce=nonce,
                verification_followup_ids_json=json.dumps(staged_ids),
                expected_verdict_status=None,
                observed_terminal_status=None,
                acknowledged_at=None,
                acknowledge_note=None,
                last_error=None,
            )

            def check_basis(
                store: LocalRunStore, live: CoachingHypothesis, followups: list[CanonicalRun]
            ) -> None:
                record = self.store.get_cohort(hypothesis_id)
                if (
                    record is None
                    or record.status_sync != "pending_verification"
                    or record.verification_nonce != nonce
                    or live.status != HypothesisStatus.TESTING
                    or self._staged_run_ids(live, only_session_id=only_session_id) != staged_ids
                ):
                    raise CohortEligibilityError(
                        "COHORT_CANDIDATE_SET_CHANGED",
                        staged_ids,
                        "The cohort or staged runs changed before verification commit",
                    )

            def on_verdict_committed(store: LocalRunStore, updated: CoachingHypothesis) -> None:
                now = _now()
                self.store.set_cohort_sync_state(
                    hypothesis_id,
                    "verdict_saved",
                    expected_state="pending_verification",
                    nonce=nonce,
                    expected_verdict_status=updated.status,
                    last_verified_at=now,
                    completed_at=now if updated.status in _FINAL else None,
                )

            try:
                updated = pipeline.verify_hypothesis_on_runs(
                    self.run_store,
                    hypothesis_id=hypothesis_id,
                    followup_run_ids=staged_ids,
                    track_geometry=track_geometry,
                    require_active_followups=True,
                    pre_save_hook=check_basis,
                    post_save_hook=on_verdict_committed,
                )
            except (
                KeyError,
                ValueError,
                RunLifecycleEligibilityError,
                RunPendingDeletionError,
                pipeline.RunExcludedError,
            ) as exc:
                self._recover_precommit_failure(hypothesis_id, nonce, exc)
                raise

            self._finalize_verdict(hypothesis_id, nonce)
        self._notify()
        return CohortVerificationOutcome(
            hypothesis_id=hypothesis_id,
            updated_hypothesis=updated,
            staged_run_ids=tuple(staged_ids),
        )

    def _recover_precommit_failure(self, hypothesis_id: str, nonce: str, error: Exception) -> None:
        try:
            record = self.store.get_cohort(hypothesis_id)
            if (
                record is not None
                and record.status_sync == "pending_verification"
                and record.verification_nonce == nonce
                and self.run_store.load_hypothesis(hypothesis_id).status == HypothesisStatus.TESTING
            ):
                self._clear_pending_verification(record)
        except (KeyError, RuntimeError, sqlite3.Error, CohortEligibilityError) as exc:
            error.add_note(f"Could not clear the verification checkpoint: {exc}")

    def _clear_pending_verification(self, record: HypothesisCohortRecord) -> None:
        self.store.set_cohort_sync_state(
            record.hypothesis_id,
            "in_sync",
            expected_state="pending_verification",
            nonce=record.verification_nonce,
            pre_verify_status=None,
            verification_nonce=None,
            verification_followup_ids_json="[]",
            last_error=None,
        )

    def _finalize_verdict(self, hypothesis_id: str, nonce: str | None) -> None:
        self.store.set_cohort_sync_state(
            hypothesis_id,
            "in_sync",
            expected_state="verdict_saved",
            nonce=nonce,
            pre_verify_status=None,
            verification_nonce=None,
            focus_session_id=None,
            focused_map_uid=None,
            last_error=None,
        )

    def acknowledge_terminal_cohort(
        self, hypothesis_id: str, *, decision_note: str | None = None
    ) -> CohortSummary:
        with lifecycle_operation_lock(self.base_dir):
            record = self.store.get_cohort(hypothesis_id)
            if record is None or record.status_sync != "ambiguous_verdict":
                raise CohortEligibilityError(
                    "NO_AMBIGUOUS_VERDICT", detail="The cohort has no ambiguous verdict"
                )
            hypothesis = self.run_store.load_hypothesis(hypothesis_id)
            if hypothesis.status not in _VERDICTS:
                raise CohortEligibilityError(
                    "HYPOTHESIS_NOT_TERMINAL", detail="The live hypothesis has no terminal verdict"
                )
            record = self.store.set_cohort_sync_state(
                hypothesis_id,
                "in_sync",
                expected_state="ambiguous_verdict",
                nonce=record.verification_nonce,
                pre_verify_status=None,
                verification_nonce=None,
                observed_terminal_status=hypothesis.status,
                acknowledged_at=_now(),
                acknowledge_note=decision_note,
                focus_session_id=None,
                focused_map_uid=None,
                last_error=None,
            )
            summary = self._summary(record, hypothesis)
        self._notify()
        return summary

    def reconcile_cohorts(self) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
        """Recover independently under short lifecycle locks, in deletion lock order."""
        reconciled: list[str] = []
        ambiguous: list[str] = []
        errors: list[str] = []
        with lifecycle_operation_lock(self.base_dir):
            # Legacy or direct canonical deletions can predate the staged cleanup.
            with self.run_store._connect() as core, self.store.practice_store.read() as practice:
                live = {row[0] for row in core.execute("SELECT hypothesis_id FROM hypotheses")}
                cohort_ids = practice.execute("SELECT hypothesis_id FROM hypothesis_cohorts")
                stale = sorted(
                    row[0] for row in cohort_ids if row[0] not in live
                )
            if stale:
                with self.store.practice_store.write() as conn:
                    conn.executemany(
                        "DELETE FROM hypothesis_cohorts WHERE hypothesis_id = ?",
                        [(hid,) for hid in stale],
                    )
                reconciled.extend(stale)
        for hypothesis_id in self.store.unreconciled_ids():
            try:
                with lifecycle_operation_lock(self.base_dir):
                    current = self.store.get_cohort(hypothesis_id)
                    if current is None or current.status_sync == "in_sync":
                        continue
                    if self._reconcile_cohort(current):
                        reconciled.append(hypothesis_id)
                    else:
                        ambiguous.append(hypothesis_id)
            except (
                KeyError,
                ValueError,
                RuntimeError,
                TimeoutError,
                sqlite3.Error,
                RunLifecycleEligibilityError,
                RunPendingDeletionError,
            ) as exc:
                errors.append(f"cohort {hypothesis_id}: {exc}")
        if reconciled or ambiguous:
            self._notify()
        return tuple(reconciled), tuple(ambiguous), tuple(errors)

    def _reconcile_cohort(self, cohort: HypothesisCohortRecord) -> bool:
        hypothesis_id = cohort.hypothesis_id
        if cohort.status_sync == "ambiguous_verdict":
            return False
        if cohort.status_sync == "verdict_saved":
            self._finalize_verdict(hypothesis_id, cohort.verification_nonce)
            return True
        hypothesis = self.run_store.load_hypothesis(hypothesis_id)
        if cohort.comparability_key != hypothesis.comparability_key:
            raise CohortEligibilityError(
                "HYPOTHESIS_STATE_CHANGED", detail="The hypothesis comparability group changed"
            )
        if cohort.status_sync == "pending_testing":
            if hypothesis.status in _FINAL:
                self.store.set_cohort_sync_state(
                    hypothesis_id,
                    "in_sync",
                    expected_state="pending_testing",
                    target_status=None,
                    last_error=f"The {hypothesis.status} verdict superseded the pending transition",
                )
                return True
            self._complete_transition(cohort, hypothesis)
            return True
        if hypothesis.status == HypothesisStatus.TESTING:
            self._clear_pending_verification(cohort)
            return True
        if hypothesis.status in _VERDICTS:
            self.store.set_cohort_sync_state(
                hypothesis_id,
                "ambiguous_verdict",
                expected_state="pending_verification",
                nonce=cohort.verification_nonce,
                observed_terminal_status=hypothesis.status,
                last_error="A terminal verdict exists without the cohort commit checkpoint",
            )
            return False
        raise CohortEligibilityError(
            "HYPOTHESIS_STATE_CHANGED",
            detail=f"Cannot reconcile pending verification with status {hypothesis.status.value}",
        )
