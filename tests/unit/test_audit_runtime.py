"""Regression checks for local HTTP boundaries and worker ownership."""

import sqlite3
import threading
from unittest.mock import Mock

from vektor.watcher.service import TelemetryWatcherService


def test_watcher_survives_failure_to_record_failure():
    store = Mock()
    store.set_runtime_state.side_effect = sqlite3.OperationalError("disk full")
    service = TelemetryWatcherService(run_store=Mock(), watcher_store=store)

    def fail():
        service._stop_event.set()
        raise OSError("disk full")

    service._sync_observer_watches = fail
    service._run_loop()


def test_watcher_keeps_thread_until_it_exits():
    release = threading.Event()
    service = TelemetryWatcherService(run_store=Mock(), watcher_store=Mock())
    thread = threading.Thread(target=release.wait)
    service._worker = thread
    thread.start()
    try:
        assert service.stop(timeout_s=0.01) is False
        assert service._worker is thread
        assert service.is_running
    finally:
        release.set()
        thread.join()
    assert service.stop(timeout_s=0.01) is True


def test_narrator_retains_owner_while_thread_is_alive(tmp_path):
    from vektor.narrator.worker import NarratorWorkerService

    release = threading.Event()
    owner = Mock()
    service = NarratorWorkerService(
        run_store=Mock(), narrator_store=Mock(), prefs_store=Mock(), client=Mock(), lock=owner
    )
    thread = threading.Thread(target=release.wait)
    service._thread = thread
    thread.start()
    try:
        assert service.stop(timeout_s=0.01) is False
        assert service._thread is thread
        owner.release.assert_not_called()
    finally:
        release.set()
        thread.join()
    assert service.stop(timeout_s=0.01) is True
    owner.release.assert_called_once()


def test_narrator_does_not_claim_jobs_during_capture():
    from vektor.narrator.worker import NarratorWorkerService

    store = Mock()
    service = NarratorWorkerService(
        run_store=Mock(),
        narrator_store=store,
        prefs_store=Mock(),
        client=Mock(),
        lock=Mock(),
        capture_active=lambda: True,
    )
    thread = threading.Thread(target=service._run_loop)
    service._thread = thread
    thread.start()
    service._stop_event.wait(0.05)
    assert service.stop(timeout_s=1.0)
    store.claim_next_queued.assert_not_called()


def test_invalid_claimed_narration_is_failed_instead_of_stuck():
    from vektor.narrator.worker import NarratorWorkerService

    store = Mock()
    store.get_job_inputs.return_value = ("invalid json", {})
    service = NarratorWorkerService(
        run_store=Mock(), narrator_store=store, prefs_store=Mock(), client=Mock(), lock=Mock()
    )
    rec = Mock(narration_id="bad", scope="run_debrief", deterministic_markdown="Measured fallback")
    service._execute_job(rec)
    assert store.complete_narration.call_args.kwargs["status"] == "failed"
    assert store.complete_narration.call_args.kwargs["error_code"] == "INVALID_JOB_PAYLOAD"


def test_temporary_narrator_worker_also_observes_capture(tmp_path):
    from vektor.narrator.worker import NarratorWorkerService
    from vektor.storage.store import LocalRunStore
    from vektor.watcher.db import WatcherStore

    store = LocalRunStore(tmp_path)
    worker = NarratorWorkerService(
        run_store=store, narrator_store=Mock(), prefs_store=Mock(), client=Mock(), lock=Mock()
    )
    assert not worker.capture_active()
    (tmp_path / "capture.active").touch()
    assert worker.capture_active()
    (tmp_path / "capture.active").unlink()
    captures = tmp_path / "registered-telemetry"
    captures.mkdir()
    WatcherStore(tmp_path).upsert_source(captures)
    (captures / "active.jsonl.part").touch()
    assert worker.capture_active()
