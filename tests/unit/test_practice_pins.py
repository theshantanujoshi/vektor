"""Pin deletion identity, filesystem probes, and crash recovery."""

from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier, Event

import pytest

from vektor.overlay.prefs import MapOverlayPin, OverlayPrefsStore
from vektor.practice import generations, pins
from vektor.practice.generations import DurablePinGenerationStore
from vektor.practice.pins import (
    LocalOverlayPinSnapshotReader,
    PinClearConfigurationError,
    Stage0PinIdentity,
    SynchronizedOverlayPinClearExecutor,
)
from vektor.practice.service import PracticeService
from vektor.storage.store import LocalRunStore

MAP = "map"
COMP = "comparable"
HYP = "deleted-hypothesis"
STAMP = "2026-01-08T00:00:00+00:00"


def _intent(snapshot: Stage0PinIdentity, *, targets: tuple[str, ...] = (HYP,), empty: bool = False):
    return {
        "map_uid": snapshot.map_uid,
        "comparability_key": COMP,
        "target_hypothesis_ids_json": json.dumps(targets),
        "clear_if_empty_comp": empty,
        "stage0_prefs_path": snapshot.prefs_path,
        "stage0_pin_capture_status": snapshot.capture_status,
        "stage0_pin_identity_mode": snapshot.identity_mode,
        "stage0_pin_generation_id": snapshot.generation_id,
        "stage0_pin_comparability_key": snapshot.comparability_key,
        "stage0_pin_hypothesis_id": snapshot.hypothesis_id,
        "stage0_pin_updated_at": snapshot.updated_at,
        "stage0_pin_sha256": snapshot.pin_sha256,
    }


def _production(home: Path):
    prefs = OverlayPrefsStore(home)
    journal = DurablePinGenerationStore(home, prefs_store=prefs)
    executor = SynchronizedOverlayPinClearExecutor(
        home,
        prefs_store=prefs,
        pin_generation_provider=journal,
        all_pin_writers_lifecycle_locked=True,
    )
    return prefs, journal, executor


def _observational(home: Path) -> SynchronizedOverlayPinClearExecutor:
    return SynchronizedOverlayPinClearExecutor(
        home,
        require_generation_identity=False,
        allow_observational_timestamp_test_only=True,
    )


def _fixed_pin_timestamp(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        generations, "MapOverlayPin", lambda **fields: MapOverlayPin(updated_at=STAMP, **fields)
    )


def test_stage0_documents_absence_and_preserves_unreadable_preferences(tmp_path: Path) -> None:
    reader = LocalOverlayPinSnapshotReader(tmp_path)
    absent = reader.capture_pin_identity(MAP)
    assert (absent.capture_status, absent.identity_mode) == (
        "captured_absent",
        "observational_timestamp_only",
    )
    path = tmp_path / "overlay_prefs.json"
    assert not path.exists()
    path.write_bytes(b"  \n")
    assert reader.capture_pin_identity(MAP).capture_status == "unverified"
    path.write_text(
        json.dumps({"pinned_by_map": {MAP: {"comparability_key": COMP}}}), encoding="utf-8"
    )
    invalid = reader.capture_pin_identity(MAP)
    assert invalid.capture_status == "unverified"
    assert invalid.pin_present
    missing_parent = LocalOverlayPinSnapshotReader(tmp_path / "nonexistent")
    assert missing_parent.capture_pin_identity(MAP).capture_status == "unverified"
    assert not (tmp_path / "nonexistent").exists()


@pytest.mark.parametrize("replacement", ["directory", "invalid", "whitespace", "broken_symlink"])
def test_existing_bad_prefs_cannot_become_observed_absence(
    tmp_path: Path, replacement: str
) -> None:
    executor = _observational(tmp_path)
    executor.prefs_store.pin_map(MAP, comparability_key=COMP, hypothesis_id=HYP)
    row = _intent(executor.snapshot_reader.capture_pin_identity(MAP))
    path = executor.prefs_store.prefs_path
    path.unlink()
    if replacement == "directory":
        path.mkdir()
    elif replacement == "broken_symlink":
        try:
            path.symlink_to(tmp_path / "missing-prefs.json")
        except OSError as exc:
            pytest.skip(f"Symlinks are unavailable: {exc}")
    else:
        path.write_bytes(b"  " if replacement == "whitespace" else b"{")

    assert executor.snapshot_reader.capture_pin_identity(MAP).capture_status == "unverified"
    result = executor.execute(row)
    assert result.status == "pending"
    if replacement in ("directory", "broken_symlink"):
        assert (result.file_state, result.resolution_code) == ("io_error", "prefs_io_error")
    else:
        assert result.file_state == "empty_or_malformed"
        assert result.resolution_code == "empty_or_malformed_prefs_file"


def test_pin_clear_preconditions_and_stale_timestamp_precede_absence(tmp_path: Path) -> None:
    prefs, _, executor = _production(tmp_path)
    observed = LocalOverlayPinSnapshotReader(tmp_path).capture_pin_identity(MAP)
    row = _intent(observed)
    cases = (
        ({"stage0_prefs_path": str(tmp_path / "other.json")}, "prefs_path_mismatch"),
        ({"stage0_pin_identity_mode": "unverified"}, "unverified_stage0_identity"),
        ({"target_hypothesis_ids_json": "[null]"}, "invalid_stage0_pin_metadata"),
        ({"stage0_pin_identity_mode": "generation_token"}, "invalid_stage0_pin_metadata"),
        ({}, "legacy_timestamp_only_intent_unverified"),
    )
    for patch, code in cases:
        result = executor.execute(row | patch)
        assert (result.status, result.file_state, result.resolution_code) == (
            "deferred_unverified",
            "not_inspected",
            code,
        )
    assert not prefs.prefs_path.exists()
    with pytest.raises(PinClearConfigurationError):
        SynchronizedOverlayPinClearExecutor(tmp_path)
    with pytest.raises(PinClearConfigurationError):
        SynchronizedOverlayPinClearExecutor(tmp_path, require_generation_identity=False)


class _MissingAbsenceGeneration:
    is_durable_nonreusable = True

    def current_generation_id(self, map_uid: str, *, pin: MapOverlayPin | None) -> str | None:
        return "pin-generation" if pin is not None else None


def test_missing_absence_generation_defers_capture_and_recovery(tmp_path: Path) -> None:
    executor = SynchronizedOverlayPinClearExecutor(
        tmp_path,
        pin_generation_provider=_MissingAbsenceGeneration(),
        all_pin_writers_lifecycle_locked=True,
    )
    assert executor.snapshot_reader.capture_pin_identity(MAP).capture_status == "unverified"
    executor.prefs_store.pin_map(MAP, comparability_key=COMP, hypothesis_id=HYP)
    row = _intent(executor.snapshot_reader.capture_pin_identity(MAP))
    assert row["stage0_pin_generation_id"] == "pin-generation"
    executor.prefs_store.prefs_path.unlink()
    result = executor.execute(row)
    assert (result.status, result.file_state, result.resolution_code) == (
        "deferred_unverified",
        "absent_file",
        "unreliable_live_pin_identity",
    )


def test_unchanged_pin_is_cleared_and_recovery_reports_only_observation(tmp_path: Path) -> None:
    prefs, journal, executor = _production(tmp_path)
    journal.pin_map(MAP, comparability_key=COMP, hypothesis_id=HYP)
    snapshot = executor.snapshot_reader.capture_pin_identity(MAP)
    row = _intent(snapshot)
    first = executor.execute(row)
    assert (first.status, first.resolution_code) == ("applied", "cleared_by_executor")
    assert prefs.get_pin(MAP) is None

    _, _, restarted = _production(tmp_path)
    repeated = restarted.execute(row)
    assert (repeated.status, repeated.resolution_code) == ("applied", "observed_absent_pin")
    assert (
        restarted.snapshot_reader.capture_pin_identity(MAP).generation_id != snapshot.generation_id
    )
    journal.pin_map(MAP, comparability_key=COMP, hypothesis_id="new-hypothesis")
    assert restarted.execute(row).resolution_code == "pin_changed_since_stage0"
    assert prefs.get_pin(MAP).hypothesis_id == "new-hypothesis"


def test_repin_with_identical_bytes_and_clear_reinstall_both_advance_generation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fixed_pin_timestamp(monkeypatch)
    prefs, journal, executor = _production(tmp_path)
    journal.pin_map(MAP, comparability_key=COMP, hypothesis_id=HYP)
    first = executor.snapshot_reader.capture_pin_identity(MAP)
    original_bytes = prefs.prefs_path.read_bytes()
    journal.pin_map(MAP, comparability_key=COMP, hypothesis_id=HYP)
    second = executor.snapshot_reader.capture_pin_identity(MAP)
    assert prefs.prefs_path.read_bytes() == original_bytes
    assert second.pin_sha256 == first.pin_sha256
    assert second.generation_id != first.generation_id
    assert executor.execute(_intent(first)).resolution_code == "pin_changed_since_stage0"

    journal.clear_pin(MAP)
    journal.pin_map(MAP, comparability_key=COMP, hypothesis_id=HYP)
    assert prefs.prefs_path.read_bytes() == original_bytes
    assert executor.execute(_intent(second)).resolution_code == "pin_changed_since_stage0"

    observational = _observational(tmp_path)
    timestamp_only = observational.snapshot_reader.capture_pin_identity(MAP)
    journal.pin_map(MAP, comparability_key=COMP, hypothesis_id=HYP)
    assert observational.snapshot_reader.capture_pin_identity(MAP) == timestamp_only


@pytest.mark.parametrize("after_replace", [False, True])
def test_crash_at_equal_byte_replacement_retires_previous_and_reserved_generations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, after_replace: bool
) -> None:
    # Establish a current-format library before installing context-free test pins;
    # pre-existing unversioned pins correctly require legacy scope migration.
    store = LocalRunStore(tmp_path)
    _fixed_pin_timestamp(monkeypatch)
    prefs, journal, executor = _production(tmp_path)
    journal.pin_map(MAP, comparability_key=COMP, hypothesis_id=HYP)
    before = executor.snapshot_reader.capture_pin_identity(MAP)
    original_bytes = prefs.prefs_path.read_bytes()
    actual_replace = generations._replace_prefs_file

    def crash(path: Path, *, before: bytes | None, after: bytes) -> None:
        assert before == after
        if after_replace:
            actual_replace(path, before=before, after=after)
        raise RuntimeError("simulated process interruption")

    monkeypatch.setattr(generations, "_replace_prefs_file", crash)
    with pytest.raises(RuntimeError, match="simulated process interruption"):
        journal.pin_map(MAP, comparability_key=COMP, hypothesis_id=HYP)
    assert prefs.prefs_path.read_bytes() == original_bytes

    _, _, restarted = _production(tmp_path)
    row = _intent(before)
    assert restarted.snapshot_reader.capture_pin_identity(MAP).capture_status == "unverified"
    assert restarted.execute(row).resolution_code == "unreliable_live_pin_identity"
    service = PracticeService(
        base_dir=tmp_path, run_store=store, pin_clear_executor=restarted,
    )
    assert not service.reconcile().errors
    recovered = restarted.snapshot_reader.capture_pin_identity(MAP)
    assert recovered.capture_status == "captured_present"
    prior_epoch, prior_sequence = before.generation_id.split(":")
    recovered_epoch, recovered_sequence = recovered.generation_id.split(":")
    assert recovered_epoch == prior_epoch
    assert int(recovered_sequence) > int(prior_sequence) + 1
    assert restarted.execute(row).resolution_code == "pin_changed_since_stage0"
    assert prefs.prefs_path.read_bytes() == original_bytes


def test_crash_between_clear_replacement_and_generation_commit_defers_absence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prefs, journal, executor = _production(tmp_path)
    journal.pin_map(MAP, comparability_key=COMP, hypothesis_id=HYP)
    row = _intent(executor.snapshot_reader.capture_pin_identity(MAP))
    actual_replace = generations._replace_prefs_file

    def crash(path: Path, *, before: bytes | None, after: bytes) -> None:
        actual_replace(path, before=before, after=after)
        raise RuntimeError("simulated process interruption")

    monkeypatch.setattr(generations, "_replace_prefs_file", crash)
    with pytest.raises(RuntimeError, match="simulated process interruption"):
        executor.execute(row)
    assert prefs.get_pin(MAP) is None
    _, _, restarted = _production(tmp_path)
    result = restarted.execute(row)
    assert (result.status, result.file_state, result.resolution_code) == (
        "deferred_unverified",
        "present_no_pin",
        "unreliable_live_pin_identity",
    )


def test_entire_preferences_digest_is_required_for_generation(tmp_path: Path) -> None:
    prefs, journal, executor = _production(tmp_path)
    journal.pin_map(MAP, comparability_key=COMP, hypothesis_id=HYP)
    captured = executor.snapshot_reader.capture_pin_identity(MAP)
    prefs.prefs_path.write_bytes(prefs.prefs_path.read_bytes() + b"\n")
    assert executor.execute(_intent(captured)).resolution_code == "unreliable_live_pin_identity"
    assert prefs.get_pin(MAP) is not None
    journal.recover()
    assert executor.execute(_intent(captured)).resolution_code == "pin_changed_since_stage0"


def test_incomplete_generation_metadata_cannot_renew_old_counters(tmp_path: Path) -> None:
    prefs, journal, executor = _production(tmp_path)
    journal.pin_map(MAP, comparability_key=COMP, hypothesis_id=HYP)
    row = _intent(executor.snapshot_reader.capture_pin_identity(MAP))
    prefs.prefs_path.write_bytes(prefs.prefs_path.read_bytes() + b"\n")
    journal.recover()
    with closing(sqlite3.connect(journal.db_path)) as conn, conn:
        raw = conn.execute("SELECT payload FROM generation_state WHERE id = 1").fetchone()[0]
        state = json.loads(raw)
        assert state["generations"] == {}
        del state["sequence"]
        conn.execute("UPDATE generation_state SET payload = ?", (json.dumps(state),))

    assert executor.snapshot_reader.capture_pin_identity(MAP).capture_status == "unverified"
    assert executor.execute(row).resolution_code == "unreliable_live_pin_identity"
    assert prefs.get_pin(MAP) is not None


def test_empty_comp_uses_live_database_and_excludes_pending_deletes(tmp_path: Path) -> None:
    prefs, journal, executor = _production(tmp_path)
    journal.pin_map(MAP, comparability_key=COMP)
    row = _intent(executor.snapshot_reader.capture_pin_identity(MAP), targets=(), empty=True)
    db_path = tmp_path / "vektor.db"
    unavailable = executor.execute(row)
    assert (unavailable.status, unavailable.resolution_code) == ("pending", "core_db_unavailable")
    assert not db_path.exists()

    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute("CREATE TABLE runs (run_id TEXT, comparability_key TEXT)")
        conn.execute("INSERT INTO runs VALUES (?, ?)", ("repopulated", COMP))
    assert executor.execute(row).resolution_code == "comparability_repopulated"
    assert prefs.get_pin(MAP) is not None

    practice = tmp_path / "practice.db"
    with closing(sqlite3.connect(practice)) as conn, conn:
        conn.execute("CREATE TABLE pending_deletes (run_id TEXT, stage TEXT)")
        conn.execute("INSERT INTO pending_deletes VALUES (?, ?)", ("repopulated", "finalized"))
    assert executor.execute(row).resolution_code == "comparability_repopulated"
    with closing(sqlite3.connect(practice)) as conn, conn:
        conn.execute("UPDATE pending_deletes SET stage = 'recorded'")
    assert executor.execute(row).resolution_code == "cleared_by_executor"
    assert prefs.get_pin(MAP) is None


def test_external_write_before_replace_is_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prefs, journal, executor = _production(tmp_path)
    journal.pin_map(MAP, comparability_key=COMP, hypothesis_id=HYP)
    row = _intent(executor.snapshot_reader.capture_pin_identity(MAP))
    external = prefs.prefs_path.read_bytes().replace(HYP.encode(), b"external-pin")
    actual_replace = pins._replace_prefs_file

    def drift(path: Path, *, before: bytes | None, after: bytes) -> None:
        path.write_bytes(external)
        actual_replace(path, before=before, after=after)

    monkeypatch.setattr(generations, "_replace_prefs_file", drift)
    result = executor.execute(row)
    assert (result.status, result.resolution_code) == ("pending", "external_prefs_drift")
    assert prefs.prefs_path.read_bytes() == external


def test_cooperating_writer_cannot_lose_new_pin_during_clear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prefs, journal, executor = _production(tmp_path)
    journal.pin_map(MAP, comparability_key=COMP)
    row = _intent(executor.snapshot_reader.capture_pin_identity(MAP), targets=(), empty=True)
    checking = Barrier(2, timeout=5)
    writer_started = Event()

    def empty_comp(key: str) -> int:
        assert key == COMP
        checking.wait()
        assert writer_started.wait(timeout=5)
        return 0

    def write_new_pin() -> None:
        writer_started.set()
        journal.pin_map(MAP, comparability_key=COMP, hypothesis_id="new-pin")

    monkeypatch.setattr(executor, "_comparability_run_count", empty_comp)
    with ThreadPoolExecutor(max_workers=2) as pool:
        clearing = pool.submit(executor.execute, row)
        checking.wait()
        writing = pool.submit(write_new_pin)
        assert clearing.result(timeout=10).resolution_code == "cleared_by_executor"
        writing.result(timeout=10)
    assert prefs.get_pin(MAP).hypothesis_id == "new-pin"
