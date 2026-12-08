"""Cohort membership, verification provenance, and cross-database recovery."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from threading import Barrier, Event

import pytest

from vektor import pipeline
from vektor.adapters.trackmania.synthetic import (
    build_synthetic_circuit_geometry,
    generate_synthetic_suite,
)
from vektor.core.schema import HypothesisStatus
from vektor.practice.cohorts import CohortEligibilityError, CohortService
from vektor.practice.db import PracticeStore
from vektor.practice.service import PracticeService
from vektor.practice.tombstones import (
    RunLifecycleEligibilityError,
    delete_execution_lock,
)
from vektor.storage.store import LocalRunStore, ReferenceCitationError


@dataclass(frozen=True)
class CohortFixture:
    service: CohortService
    db: PracticeStore
    run_store: LocalRunStore
    hypothesis_id: str
    session_a: str
    session_b: str
    run_ids: list[str]


@pytest.fixture(scope="module")
def synthetic_data():
    suite = generate_synthetic_suite()
    refs = suite["refs"]
    track = build_synthetic_circuit_geometry(suite["spec"], refs)
    return refs, suite["baseline_runs"], suite["complied_runs"], track


@pytest.fixture
def cohort(tmp_path: Path, synthetic_data) -> CohortFixture:
    refs, baseline, followups, track = synthetic_data
    store = LocalRunStore(tmp_path)
    db = PracticeStore(tmp_path / "practice.db")
    for run in [*refs, *baseline]:
        store.save_run(run)
    _, hypotheses = pipeline.analyze_run_against_references(
        store,
        player_run_id=baseline[-1].run_id,
        reference_run_ids=[run.run_id for run in refs],
        track_geometry=track,
    )
    for run in followups:
        store.save_run(run)
    hypothesis = hypotheses[0]
    key = hypothesis.comparability_key
    player_id = baseline[-1].player_id
    first = db.create_session(player_id, key, "First set")
    second = db.create_session(player_id, key, "Second set", close_existing=True)
    db.assign_run_to_session(followups[0].run_id, first.session_id, key)
    db.assign_run_to_session(followups[1].run_id, second.session_id, key)
    db.assign_run_to_session(baseline[-1].run_id, first.session_id, key)
    return CohortFixture(
        CohortService(tmp_path, store, db),
        db,
        store,
        hypothesis.hypothesis_id,
        first.session_id,
        second.session_id,
        [run.run_id for run in followups],
    )


def _stage_all(cohort: CohortFixture) -> None:
    cohort.service.start_testing(cohort.hypothesis_id, session_id=cohort.session_a)
    cohort.service.add_session_to_cohort(cohort.hypothesis_id, cohort.session_b)
    cohort.service.stage_cohort_run(cohort.hypothesis_id, cohort.run_ids[2])


def test_force_retry_recovers_actual_cascade_and_original_pin_snapshot(
    cohort: CohortFixture, monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = PracticeService(base_dir=cohort.service.base_dir, run_store=cohort.run_store,
                              practice_store=cohort.db)
    hyp = cohort.run_store.load_hypothesis(cohort.hypothesis_id)
    baseline = hyp.baseline_run_ids[-1]
    cohort.service.start_testing(hyp.hypothesis_id, session_id=cohort.session_a)

    def citation_conflict(*args, **kwargs):
        raise ReferenceCitationError("citation changed")

    with monkeypatch.context() as patch:
        patch.setattr(cohort.run_store, "_delete_run_staged_recovery", citation_conflict)
        with pytest.raises(ReferenceCitationError):
            service.delete_run(baseline)
    pending = cohort.db.get_pending_delete(baseline)
    stage0 = json.loads(pending.pre_delete_snapshot_json)
    # Simulate a pre-fence producer that introduced a new citation between stores.
    late = hyp.model_copy(update={"hypothesis_id": "late-hypothesis"})
    with cohort.run_store._write_tx() as conn:
        conn.execute("INSERT INTO hypotheses VALUES (?, ?, ?, ?, ?)", (
            late.hypothesis_id, late.comparability_key, late.segment_id, late.status.value,
            late.model_dump_json(),
        ))

    def interrupt(*args, **kwargs):
        raise RuntimeError("after operator upgrade")

    with monkeypatch.context() as patch:
        patch.setattr(service, "_advance", interrupt)
        with pytest.raises(RuntimeError, match="operator upgrade"):
            service.delete_run(baseline, force=True, delete_source_file=True)
    resumed = cohort.db.get_pending_delete(baseline)
    assert resumed.force_delete and resumed.delete_source_file
    assert resumed.stage == "watcher_tombstoned"
    assert service.reconcile().recovered_deletes == (baseline,)
    assert cohort.service.get_cohort(hyp.hypothesis_id) is None
    pins, _ = cohort.db.list_pending_outbox_items()
    assert late.hypothesis_id in json.loads(pins[0]["target_hypothesis_ids_json"])
    assert pins[0]["stage0_pin_capture_status"] == stage0["stage0_pin_identity"]["capture_status"]


def test_session_scoped_verification_and_orphan_cleanup(cohort: CohortFixture) -> None:
    _stage_all(cohort)
    service, hid = cohort.service, cohort.hypothesis_id
    with pytest.raises(ValueError, match="must belong to the cohort"):
        service.verify_staged_cohort(hid, only_session_id="missing-session")
    verified = service.verify_staged_cohort(hid, only_session_id=cohort.session_b)
    assert verified.staged_run_ids == (cohort.run_ids[1],)
    with cohort.run_store._write_tx() as conn:
        conn.execute("DELETE FROM hypotheses WHERE hypothesis_id = ?", (hid,))
    assert service.reconcile_cohorts() == ((hid,), (), ())
    assert service.get_cohort(hid) is None


@pytest.mark.parametrize("error", [KeyError("missing input"), ValueError("bad alignment")])
def test_invalid_verification_input_resets_pending_checkpoint(
    cohort: CohortFixture, monkeypatch: pytest.MonkeyPatch, error: Exception,
) -> None:
    _stage_all(cohort)

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(pipeline, "verify_hypothesis_on_runs", fail)
    with pytest.raises(type(error)):
        cohort.service.verify_staged_cohort(cohort.hypothesis_id)
    assert cohort.service.get_cohort(cohort.hypothesis_id).status_sync == "in_sync"


def test_membership_overrides_focus_and_verified_verdict(cohort: CohortFixture) -> None:
    service, hypothesis_id = cohort.service, cohort.hypothesis_id
    with pytest.raises(CohortEligibilityError, match="requires TESTING"):
        service.verify_staged_cohort(hypothesis_id)
    assert service.get_cohort(hypothesis_id) is None

    _stage_all(cohort)
    assert service.list_staged_cohort_runs(hypothesis_id) == cohort.run_ids
    service.focus_cohort(hypothesis_id, cohort.session_b)
    removed = service.remove_session_from_cohort(hypothesis_id, cohort.session_b)
    assert removed.focus_session_id is None
    assert removed.focused_map_uid is None
    assert removed.session_ids == (cohort.session_a,)
    assert service.list_staged_cohort_runs(hypothesis_id) == cohort.run_ids[::2]

    first = cohort.run_ids[0]
    service.exclude_cohort_run(hypothesis_id, first, reason="Noisy capture")
    assert service.list_staged_cohort_runs(hypothesis_id) == [cohort.run_ids[2]]
    assert cohort.db.get_curation(first) is None
    service.stage_cohort_run(hypothesis_id, first)
    cohort.db.set_curation(first, "excluded")
    assert service.list_staged_cohort_runs(hypothesis_id) == [cohort.run_ids[2]]
    cohort.db.set_curation(first, "active")
    service.add_session_to_cohort(hypothesis_id, cohort.session_b)

    verified = service.verify_staged_cohort(hypothesis_id)
    assert verified.staged_run_ids == tuple(cohort.run_ids)
    assert verified.updated_hypothesis.status == HypothesisStatus.SUPPORTED
    assert cohort.run_store.load_hypothesis(hypothesis_id) == verified.updated_hypothesis
    assert service.get_cohort(hypothesis_id).status_sync == "in_sync"
    with pytest.raises(CohortEligibilityError, match="Cannot start testing from supported"):
        service.continue_testing(hypothesis_id)
    with pytest.raises(CohortEligibilityError, match="Cannot reset a supported hypothesis"):
        service.reset_cohort(hypothesis_id)


def test_post_commit_checkpoint_fault_requires_acknowledgement(
    cohort: CohortFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, hypothesis_id = cohort.service, cohort.hypothesis_id
    _stage_all(cohort)
    set_state = service.store.set_cohort_sync_state

    def fail_verdict_checkpoint(hid, state, **kwargs):
        if state == "verdict_saved":
            raise RuntimeError("simulated crash after canonical commit")
        return set_state(hid, state, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(service.store, "set_cohort_sync_state", fail_verdict_checkpoint)
        with pytest.raises(RuntimeError, match="after canonical commit"):
            service.verify_staged_cohort(hypothesis_id)

    pending = service.get_cohort(hypothesis_id)
    assert pending.status_sync == "pending_verification"
    assert pending.hypothesis_status == HypothesisStatus.SUPPORTED
    assert pending.verification_followup_ids_json == tuple(cohort.run_ids)
    with delete_execution_lock(service.base_dir):
        assert service.reconcile_cohorts() == ((), (hypothesis_id,), ())
    ambiguous = service.get_cohort(hypothesis_id)
    assert ambiguous.status_sync == "ambiguous_verdict"
    assert ambiguous.observed_terminal_status == HypothesisStatus.SUPPORTED
    assert ambiguous.expected_verdict_status is None
    assert ambiguous.last_verified_at is None
    assert ambiguous.completed_at is None
    with pytest.raises(CohortEligibilityError, match="ambiguous_verdict"):
        service.remove_session_from_cohort(hypothesis_id, cohort.session_b)

    acknowledged = service.acknowledge_terminal_cohort(hypothesis_id, decision_note="Confirmed")
    assert acknowledged.status_sync == "in_sync"
    assert acknowledged.acknowledge_note == "Confirmed"
    assert acknowledged.acknowledged_at is not None
    assert acknowledged.last_verified_at is None
    with delete_execution_lock(service.base_dir):
        assert service.reconcile_cohorts() == ((), (), ())


def test_reconcile_finishes_durable_verdict_marker(
    cohort: CohortFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, hypothesis_id = cohort.service, cohort.hypothesis_id
    _stage_all(cohort)

    def fail_finalization(hid, nonce):
        raise RuntimeError("simulated crash after durable verdict marker")

    with monkeypatch.context() as patch:
        patch.setattr(service, "_finalize_verdict", fail_finalization)
        with pytest.raises(RuntimeError, match="after durable verdict marker"):
            service.verify_staged_cohort(hypothesis_id)
    saved = service.get_cohort(hypothesis_id)
    assert saved.status_sync == "verdict_saved"
    assert saved.expected_verdict_status == HypothesisStatus.SUPPORTED
    with delete_execution_lock(service.base_dir):
        assert service.reconcile_cohorts() == ((hypothesis_id,), (), ())
    synced = service.get_cohort(hypothesis_id)
    assert synced.status_sync == "in_sync"
    assert synced.completed_at == saved.completed_at
    assert synced.last_verified_at == saved.last_verified_at


@pytest.mark.parametrize("committed", [False, True])
def test_reconcile_retries_or_finishes_pending_testing(
    cohort: CohortFixture, monkeypatch: pytest.MonkeyPatch, committed: bool
) -> None:
    service, hypothesis_id = cohort.service, cohort.hypothesis_id
    transition = cohort.run_store.transition_hypothesis_status

    def fail_transition(*args, **kwargs):
        if committed:
            transition(*args, **kwargs)
        raise RuntimeError("simulated transition interruption")

    with monkeypatch.context() as patch:
        patch.setattr(cohort.run_store, "transition_hypothesis_status", fail_transition)
        with pytest.raises(RuntimeError, match="transition interruption"):
            service.start_testing(hypothesis_id, session_id=cohort.session_a)
    assert service.get_cohort(hypothesis_id).status_sync == "pending_testing"
    with delete_execution_lock(service.base_dir):
        assert service.reconcile_cohorts() == ((hypothesis_id,), (), ())
    synced = service.get_cohort(hypothesis_id)
    assert synced.status_sync == "in_sync"
    assert synced.hypothesis_status == HypothesisStatus.TESTING
    assert synced.session_ids == (cohort.session_a,)
    reset = service.reset_cohort(hypothesis_id)
    assert reset.hypothesis_status == HypothesisStatus.PROPOSED
    assert reset.session_ids == ()


def test_precommit_eligibility_failure_clears_verification_checkpoint(
    cohort: CohortFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, hypothesis_id = cohort.service, cohort.hypothesis_id
    _stage_all(cohort)

    def fail_eligibility(*args, **kwargs):
        raise RunLifecycleEligibilityError("HYPOTHESIS_STATE_CHANGED")

    monkeypatch.setattr(pipeline, "verify_hypothesis_on_runs", fail_eligibility)
    with pytest.raises(RunLifecycleEligibilityError, match="HYPOTHESIS_STATE_CHANGED"):
        service.verify_staged_cohort(hypothesis_id)
    current = service.get_cohort(hypothesis_id)
    assert current.status_sync == "in_sync"
    assert current.verification_nonce is None
    assert current.hypothesis_status == HypothesisStatus.TESTING

    def interrupt_before_verdict(*args, **kwargs):
        raise RuntimeError("simulated interruption before the verdict")

    monkeypatch.setattr(pipeline, "verify_hypothesis_on_runs", interrupt_before_verdict)
    with pytest.raises(RuntimeError, match="before the verdict"):
        service.verify_staged_cohort(hypothesis_id)
    assert service.get_cohort(hypothesis_id).status_sync == "pending_verification"
    with delete_execution_lock(service.base_dir):
        assert service.reconcile_cohorts() == ((hypothesis_id,), (), ())
    assert service.get_cohort(hypothesis_id).status_sync == "in_sync"


def test_continue_after_retryable_verdict_joins_next_session(cohort: CohortFixture) -> None:
    service, hypothesis_id = cohort.service, cohort.hypothesis_id
    service.start_testing(hypothesis_id, session_id=cohort.session_a)
    verdict = service.verify_staged_cohort(hypothesis_id)
    assert verdict.updated_hypothesis.status == HypothesisStatus.NOT_EXECUTED
    testing = service.continue_testing(hypothesis_id, session_id=cohort.session_b)
    assert testing.hypothesis_status == HypothesisStatus.TESTING
    assert testing.session_ids == (cohort.session_a, cohort.session_b)
    assert service.list_staged_cohort_runs(hypothesis_id) == cohort.run_ids[:2]


def test_verification_rejects_missing_candidate_before_checkpoint(cohort: CohortFixture) -> None:
    service, hypothesis_id = cohort.service, cohort.hypothesis_id
    _stage_all(cohort)
    cohort.run_store.delete_run(cohort.run_ids[0])
    assert service.list_staged_cohort_runs(hypothesis_id) == cohort.run_ids[1:]
    with pytest.raises(KeyError, match=cohort.run_ids[0]):
        service.verify_staged_cohort(hypothesis_id)
    assert service.get_cohort(hypothesis_id).status_sync == "in_sync"


@pytest.mark.parametrize("operation", ["exclude", "delete", "reconcile"])
def test_verification_serializes_lifecycle_mutations(
    cohort: CohortFixture, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    service, hypothesis_id = cohort.service, cohort.hypothesis_id
    _stage_all(cohort)
    practice = PracticeService(
        base_dir=service.base_dir, run_store=cohort.run_store, practice_store=cohort.db
    )
    entering = Barrier(2, timeout=10)
    release = Event()
    attempted = Event()
    verify = pipeline.verify_hypothesis_on_runs

    def pause_at_checkpoint(*args, **kwargs):
        entering.wait()
        assert release.wait(timeout=10)
        return verify(*args, **kwargs)

    def mutate():
        entering.wait()
        attempted.set()
        if operation == "exclude":
            return practice.exclude_run(cohort.run_ids[0])
        if operation == "delete":
            return practice.delete_run(cohort.run_ids[0])
        return practice.reconcile()

    monkeypatch.setattr(pipeline, "verify_hypothesis_on_runs", pause_at_checkpoint)
    with ThreadPoolExecutor(max_workers=2) as executor:
        verdict = executor.submit(service.verify_staged_cohort, hypothesis_id)
        mutation = executor.submit(mutate)
        try:
            assert attempted.wait(timeout=10)
            assert service.get_cohort(hypothesis_id).status_sync == "pending_verification"
            assert not mutation.done()
        finally:
            release.set()
        assert verdict.result(timeout=10).updated_hypothesis.status == HypothesisStatus.SUPPORTED
        result = mutation.result(timeout=10)
    if operation == "reconcile":
        assert result.reconciled_cohorts == ()
        assert result.ambiguous_cohorts == ()
        assert result.errors == ()
    final = service.get_cohort(hypothesis_id)
    assert final.status_sync == "in_sync"
    if operation == "delete":
        assert final.hypothesis_status == HypothesisStatus.PROPOSED
        assert final.completed_at is None and final.last_verified_at is None
    elif operation == "exclude":
        assert final.hypothesis_status == HypothesisStatus.SUPPORTED
        assert cohort.db.get_curation(cohort.run_ids[0]).curation_status == "excluded"
