"""Serial background narrator worker with OS advisory lock & shutdown recovery."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from vektor.narrator.client import (
    ContextBudgetError,
    EndpointOfflineError,
    LocalOpenAIClient,
    ModelUnavailableError,
    RemoteEndpointRejectedError,
)
from vektor.narrator.config import NarratorPrefsStore, resolve_narrator_config
from vektor.narrator.db import NarratorStore
from vektor.narrator.locking import NarratorLock
from vektor.narrator.models import (
    HypothesisVerifyPayload,
    NarrationRecord,
    NarratorConfig,
    RunDebriefPayload,
)
from vektor.narrator.payloads import render_deterministic_fallback, render_narration_markdown
from vektor.narrator.prompts import build_narration_messages, build_repair_messages
from vektor.narrator.validator import run_grounded_generation
from vektor.storage.store import LocalRunStore
from vektor.watcher.capture import is_library_capture_active

_logger = logging.getLogger(__name__)


class NarratorWorkerService:
    """Single-concurrency background worker draining ~/.vektor/narrator.db safely."""

    def __init__(
        self,
        *,
        run_store: LocalRunStore,
        narrator_store: NarratorStore,
        prefs_store: NarratorPrefsStore,
        client: LocalOpenAIClient,
        lock: NarratorLock,
        poll_interval_s: float = 0.25,
        capture_active: Callable[[], bool] | None = None,
    ) -> None:
        self.capture_active = capture_active or (
            lambda: is_library_capture_active(self.run_store.base_dir)
        )
        self.run_store = run_store
        self.narrator_store = narrator_store
        self.prefs_store = prefs_store
        self.client = client
        self.lock = lock
        self.poll_interval_s = max(0.05, float(poll_interval_s))

        self._stop_event = threading.Event()
        self._wakeup = threading.Event()
        self._state_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._active_narration_id: str | None = None
        self._active_fallback_md: str = ""

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> bool:
        """Acquire narrator.lock, recover crashed running jobs, and start serial thread."""
        if self.is_running:
            return True
        if not self.lock.acquire():
            return False

        self.narrator_store.recover_orphaned_jobs()
        self._stop_event.clear()
        self._wakeup.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="vektor-narrator-worker",
            daemon=True,
        )
        self._thread.start()
        return True

    def notify(self) -> None:
        """Wake worker immediately after a new job is enqueued."""
        self._wakeup.set()

    def _mark_cancelled_if_running(self, narration_id: str, fallback_md: str = "") -> None:
        cur = self.narrator_store.get_narration(narration_id)
        if cur is not None and cur.status == "running":
            self.narrator_store.complete_narration(
                narration_id,
                status="failed",
                rendered_markdown=fallback_md or cur.deterministic_markdown,
                deterministic_markdown=cur.deterministic_markdown,
                error_code="CANCELLED_ON_SHUTDOWN",
                error_message="Narrator worker stopped before job finished.",
                attempt_count=cur.attempt_count,
            )

    def stop(self, *, timeout_s: float = 5.0) -> bool:
        """Stop worker, abort active HTTP requests, cancel active job, and release lock."""
        self._stop_event.set()
        self._wakeup.set()
        self.client.close_active()

        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout_s)
            if thread.is_alive():
                return False

        with self._state_lock:
            active_id = self._active_narration_id
            fallback_md = self._active_fallback_md
            self._active_narration_id = None
            self._active_fallback_md = ""
            if active_id is not None:
                self._mark_cancelled_if_running(active_id, fallback_md)

        self._thread = None
        self.lock.release()
        return True

    def _wait_for_capture(self) -> bool:
        while not self._stop_event.is_set():
            try:
                if not self.capture_active():
                    return True
            except Exception:
                _logger.exception("Capture status unavailable; deferring narration")
            self._stop_event.wait(self.poll_interval_s)
        return False

    def _run_loop(self) -> None:
        recover = False
        try:
            while not self._stop_event.is_set():
                if not self._wait_for_capture():
                    break
                try:
                    if recover:
                        self.narrator_store.recover_orphaned_jobs()
                        recover = False
                    claimed = self.narrator_store.claim_next_queued()
                    if claimed is not None:
                        self._execute_job(claimed)
                        continue
                except Exception:
                    recover = True
                    _logger.exception("Narrator queue failed; retrying next poll")
                self._wakeup.wait(timeout=self.poll_interval_s)
                self._wakeup.clear()
        finally:
            self.lock.release()

    def _job_config(
        self, rec: NarrationRecord, request_options: dict[str, object]
    ) -> NarratorConfig:
        overrides: dict[str, object] = dict(request_options)
        if rec.base_url:
            overrides["base_url"] = rec.base_url
        overrides["model"] = None if rec.model_id == "__unconfigured__" else rec.model_id
        return resolve_narrator_config(self.prefs_store, overrides=overrides)

    def _execute_job(self, rec: NarrationRecord) -> None:
        try:
            job_inputs = self.narrator_store.get_job_inputs(rec.narration_id)
            if job_inputs is None:
                raise ValueError("Claimed narration has no job inputs")
            payload_json, request_options = job_inputs
            payload: RunDebriefPayload | HypothesisVerifyPayload
            if rec.scope == "run_debrief":
                payload = RunDebriefPayload.model_validate_json(payload_json)
            else:
                payload = HypothesisVerifyPayload.model_validate_json(payload_json)
            det_md = rec.deterministic_markdown or render_deterministic_fallback(rec.scope, payload)
        except (ValueError, TypeError) as exc:
            self.narrator_store.complete_narration(
                rec.narration_id,
                status="failed",
                rendered_markdown=rec.deterministic_markdown,
                deterministic_markdown=rec.deterministic_markdown,
                error_code="INVALID_JOB_PAYLOAD",
                error_message=str(exc),
                attempt_count=0,
            )
            return

        with self._state_lock:
            if self._stop_event.is_set():
                self._mark_cancelled_if_running(rec.narration_id, det_md)
                return
            self._active_narration_id = rec.narration_id
            self._active_fallback_md = det_md

        try:
            config = self._job_config(rec, request_options)
            messages, json_schema = build_narration_messages(rec.scope, payload)

            def _gen(msgs: list[dict[str, str]]) -> tuple[str, float]:
                if not self._wait_for_capture():
                    raise RuntimeError("Narration cancelled during capture deferral")
                res = self.client.generate_structured_json(
                    config=config,
                    messages=msgs,
                    json_schema=json_schema,
                    cancel_event=self._stop_event,
                )
                return res.content, res.latency_ms

            output, grounding, latency_ms, attempts = run_grounded_generation(
                scope=rec.scope,
                payload=payload,
                generate_fn=_gen,
                initial_messages=messages,
                repair_messages_fn=lambda bad_raw, viols: build_repair_messages(
                    rec.scope, payload, invalid_raw=bad_raw, violations=viols
                ),
            )

            with self._state_lock:
                if self._stop_event.is_set():
                    self._mark_cancelled_if_running(rec.narration_id, det_md)
                    return
                if output is not None and grounding.passed:
                    rendered = render_narration_markdown(rec.scope, output, payload)
                    self.narrator_store.complete_narration(
                        rec.narration_id,
                        status="ready",
                        structured_output=output.model_dump(mode="json"),
                        rendered_markdown=rendered,
                        deterministic_markdown=det_md,
                        grounding=grounding,
                        latency_ms=latency_ms,
                        attempt_count=attempts,
                    )
                else:
                    reason = grounding.fallback_reason or "Grounding validation failed"
                    fb_md = render_deterministic_fallback(rec.scope, payload, reason=reason)
                    self.narrator_store.complete_narration(
                        rec.narration_id,
                        status="fallback",
                        structured_output=None,
                        rendered_markdown=fb_md,
                        deterministic_markdown=det_md,
                        grounding=grounding,
                        latency_ms=latency_ms,
                        error_code="GROUNDING_REJECTED",
                        error_message=reason,
                        attempt_count=attempts,
                    )
        except (
            EndpointOfflineError,
            ModelUnavailableError,
            RemoteEndpointRejectedError,
        ) as exc:
            code = (
                "REMOTE_ENDPOINT_REJECTED"
                if isinstance(exc, RemoteEndpointRejectedError)
                else (
                    "MODEL_UNAVAILABLE"
                    if isinstance(exc, ModelUnavailableError)
                    else "ENDPOINT_OFFLINE"
                )
            )
            with self._state_lock:
                if self._stop_event.is_set():
                    self._mark_cancelled_if_running(rec.narration_id, det_md)
                    return
                fb_md = render_deterministic_fallback(rec.scope, payload, reason=str(exc))
                self.narrator_store.complete_narration(
                    rec.narration_id,
                    status="unavailable",
                    rendered_markdown=fb_md,
                    deterministic_markdown=det_md,
                    error_code=code,
                    error_message=str(exc),
                    attempt_count=0,
                )
        except ContextBudgetError as exc:
            with self._state_lock:
                if self._stop_event.is_set():
                    self._mark_cancelled_if_running(rec.narration_id, det_md)
                    return
                fb_md = render_deterministic_fallback(rec.scope, payload, reason=str(exc))
                self.narrator_store.complete_narration(
                    rec.narration_id,
                    status="failed",
                    rendered_markdown=fb_md,
                    deterministic_markdown=det_md,
                    error_code="CONTEXT_BUDGET_EXCEEDED",
                    error_message=str(exc),
                    attempt_count=0,
                )
        except Exception as exc:  # pragma: no cover - defensive runtime guard
            _logger.exception("Narrator worker unexpected failure for %s", rec.narration_id)
            with self._state_lock:
                if self._stop_event.is_set():
                    self._mark_cancelled_if_running(rec.narration_id, det_md)
                    return
                fb_md = render_deterministic_fallback(rec.scope, payload, reason=str(exc))
                self.narrator_store.complete_narration(
                    rec.narration_id,
                    status="failed",
                    rendered_markdown=fb_md,
                    deterministic_markdown=det_md,
                    error_code="INTERNAL_ERROR",
                    error_message=str(exc),
                    attempt_count=0,
                )
        finally:
            with self._state_lock:
                if self._active_narration_id == rec.narration_id:
                    self._active_narration_id = None
                    self._active_fallback_md = ""
