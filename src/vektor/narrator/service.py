"""High-level orchestration for M3 narration enqueueing, stale annotation, and CLI sync."""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any

from vektor.narrator.client import LocalOpenAIClient, validate_base_url
from vektor.narrator.config import NarratorPrefsStore, resolve_narrator_config
from vektor.narrator.db import NarratorStore
from vektor.narrator.locking import NarratorLock
from vektor.narrator.models import (
    PROMPT_VERSION,
    VALIDATOR_VERSION,
    HypothesisVerifyPayload,
    NarrationRecord,
    NarrationScope,
    NarratorConfig,
    NarratorEndpointStatus,
    RunDebriefPayload,
)
from vektor.narrator.payloads import (
    RunNotAnalyzedError,
    build_hypothesis_verify_payload,
    build_run_debrief_payload,
    compute_input_hash,
    render_deterministic_fallback,
)
from vektor.narrator.worker import NarratorWorkerService
from vektor.storage.store import LocalRunStore


class NarratorService:
    """Coordinates canonical payloads, cache hashes, lock-aware workers, and endpoint probes."""

    def __init__(
        self,
        *,
        run_store: LocalRunStore,
        narrator_store: NarratorStore,
        prefs_store: NarratorPrefsStore,
        client: LocalOpenAIClient,
        worker: NarratorWorkerService | None = None,
    ) -> None:
        self.run_store = run_store
        self.narrator_store = narrator_store
        self.prefs_store = prefs_store
        self.client = client
        self.worker = worker
        self.lock_path = self.narrator_store.base_dir / "narrator.lock"

    def is_worker_active(self) -> bool:
        if self.worker is not None and self.worker.is_running:
            return True
        return NarratorLock.inspect_owner(self.lock_path) is not None

    def ensure_worker_running(self) -> bool:
        """Start attached UI worker lazily if startup saw a transient CLI lock."""
        if self.worker is None:
            return False
        if self.worker.is_running:
            return True
        return self.worker.start()

    def _build_payload(
        self, scope: NarrationScope, target_id: str
    ) -> RunDebriefPayload | HypothesisVerifyPayload:
        if scope == "run_debrief":
            return build_run_debrief_payload(self.run_store, target_id)
        return build_hypothesis_verify_payload(self.run_store, target_id)

    def _effective_model_label(self, config: NarratorConfig) -> str:
        return config.model.strip() if config.model and config.model.strip() else "__unconfigured__"

    def _current_hash_for_record(self, rec: NarrationRecord) -> str | None:
        try:
            payload = self._build_payload(rec.scope, rec.target_id)
        except (KeyError, RunNotAnalyzedError):
            return None
        return compute_input_hash(
            scope=rec.scope,
            target_id=rec.target_id,
            payload=payload,
            prompt_version=PROMPT_VERSION,
            validator_version=VALIDATOR_VERSION,
            model_id=rec.model_id,
        )

    def _annotate_stale(
        self, rec: NarrationRecord, *, live_hash: str | None = None
    ) -> NarrationRecord:
        current_hash = live_hash if live_hash is not None else self._current_hash_for_record(rec)
        if current_hash is None:
            stale = (
                rec.prompt_version != PROMPT_VERSION
                or rec.validator_version != VALIDATOR_VERSION
            )
        else:
            stale = rec.input_hash != current_hash
        if stale == rec.is_stale:
            return rec
        return rec.model_copy(update={"is_stale": stale})

    def enqueue(
        self,
        *,
        scope: NarrationScope,
        target_id: str,
        force: bool = False,
        overrides: Mapping[str, Any] | None = None,
    ) -> tuple[NarrationRecord, bool]:
        config = resolve_narrator_config(self.prefs_store, overrides=overrides)
        clean_url = validate_base_url(config.base_url, allow_remote=config.allow_remote)
        payload = self._build_payload(scope, target_id)
        model_label = self._effective_model_label(config)
        input_hash = compute_input_hash(
            scope=scope,
            target_id=target_id,
            payload=payload,
            prompt_version=PROMPT_VERSION,
            validator_version=VALIDATOR_VERSION,
            model_id=model_label,
        )
        det_md = render_deterministic_fallback(scope, payload)
        request_options = {
            "allow_remote": config.allow_remote,
            "timeout_s": config.timeout_s,
            "max_context_tokens": config.max_context_tokens,
            "max_output_tokens": config.max_output_tokens,
            "temperature": config.temperature,
        }
        rec, created = self.narrator_store.enqueue_or_reuse(
            scope=scope,
            target_id=target_id,
            comparability_key=payload.comparability_key,
            input_hash=input_hash,
            prompt_version=PROMPT_VERSION,
            validator_version=VALIDATOR_VERSION,
            model_id=model_label,
            base_url=clean_url,
            payload_json=payload.model_dump_json(),
            deterministic_markdown=det_md,
            request_options=request_options,
            force=force,
        )
        if created:
            self.ensure_worker_running()
            if self.worker is not None and self.worker.is_running:
                self.worker.notify()
        return self._annotate_stale(rec, live_hash=input_hash), created

    def enqueue_run_debrief(
        self,
        run_id: str,
        *,
        force: bool = False,
        overrides: Mapping[str, Any] | None = None,
    ) -> tuple[NarrationRecord, bool]:
        return self.enqueue(
            scope="run_debrief", target_id=run_id, force=force, overrides=overrides
        )

    def enqueue_hypothesis_verify(
        self,
        hypothesis_id: str,
        *,
        force: bool = False,
        overrides: Mapping[str, Any] | None = None,
    ) -> tuple[NarrationRecord, bool]:
        return self.enqueue(
            scope="hypothesis_verify", target_id=hypothesis_id, force=force, overrides=overrides
        )

    def enqueue_with_worker_info(
        self,
        *,
        scope: NarrationScope,
        target_id: str,
        force: bool = False,
        overrides: Mapping[str, Any] | None = None,
    ) -> tuple[NarrationRecord, bool, bool]:
        """Enqueue and also report whether a persistent background worker is active (M3-CLI-01)."""
        rec, created = self.enqueue(
            scope=scope, target_id=target_id, force=force, overrides=overrides
        )
        return rec, created, self.is_worker_active()

    def get_narration(self, narration_id: str) -> NarrationRecord | None:
        rec = self.narrator_store.get_narration(narration_id)
        if rec is None:
            return None
        return self._annotate_stale(rec)

    def list_narrations(
        self, scope: NarrationScope, target_id: str, *, limit: int = 20
    ) -> list[NarrationRecord]:
        items = self.narrator_store.list_for_target(scope, target_id, limit=limit)
        if not items:
            return []
        try:
            payload = self._build_payload(scope, target_id)
        except (KeyError, RunNotAnalyzedError):
            return [self._annotate_stale(r) for r in items]

        hash_cache: dict[str, str] = {}
        annotated: list[NarrationRecord] = []
        for item in items:
            if item.model_id not in hash_cache:
                hash_cache[item.model_id] = compute_input_hash(
                    scope=scope,
                    target_id=target_id,
                    payload=payload,
                    prompt_version=PROMPT_VERSION,
                    validator_version=VALIDATOR_VERSION,
                    model_id=item.model_id,
                )
            annotated.append(self._annotate_stale(item, live_hash=hash_cache[item.model_id]))
        return annotated

    def wait_for_terminal(
        self, narration_id: str, *, timeout_s: float = 60.0, poll_interval_s: float = 0.05
    ) -> NarrationRecord:
        deadline = time.monotonic() + max(0.5, float(timeout_s))
        while True:
            cur = self.get_narration(narration_id)
            if cur is None:
                raise KeyError(f"Narration '{narration_id}' disappeared")
            if cur.status not in ("queued", "running"):
                return cur
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"Timed out waiting for narration '{narration_id}' (status={cur.status})."
                )
            time.sleep(poll_interval_s)

    def narrate_sync(
        self,
        *,
        scope: NarrationScope,
        target_id: str,
        force: bool = False,
        overrides: Mapping[str, Any] | None = None,
        timeout_s: float | None = None,
    ) -> NarrationRecord:
        """Execute or wait for a narration synchronously for CLI default mode (M3-CLI-01)."""
        rec, _created = self.enqueue(
            scope=scope, target_id=target_id, force=force, overrides=overrides
        )
        if rec.status not in ("queued", "running"):
            return rec

        cfg = resolve_narrator_config(self.prefs_store, overrides=overrides)
        wait_budget = float(timeout_s) if timeout_s is not None else float(cfg.timeout_s) + 10.0

        deadline = time.monotonic() + max(0.5, wait_budget)
        while True:
            cur = self.get_narration(rec.narration_id)
            if cur is None:
                raise KeyError(f"Narration '{rec.narration_id}' disappeared")
            if cur.status not in ("queued", "running"):
                return cur
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"Timed out waiting for narration '{rec.narration_id}' (status={cur.status})."
                )
            if not self.is_worker_active():
                temp_lock = NarratorLock(self.lock_path, mode="cli")
                temp_worker = NarratorWorkerService(
                    run_store=self.run_store,
                    narrator_store=self.narrator_store,
                    prefs_store=self.prefs_store,
                    client=self.client,
                    lock=temp_lock,
                    poll_interval_s=0.05,
                )
                if temp_worker.start():
                    try:
                        temp_worker.notify()
                        remaining = max(0.5, deadline - time.monotonic())
                        return self.wait_for_terminal(rec.narration_id, timeout_s=remaining)
                    finally:
                        temp_worker.stop(timeout_s=5.0)
            time.sleep(0.05)

    def get_status(
        self, *, overrides: Mapping[str, Any] | None = None
    ) -> tuple[NarratorEndpointStatus, int, int, bool]:
        self.ensure_worker_running()
        config = resolve_narrator_config(self.prefs_store, overrides=overrides)
        probe = self.client.probe_status(config)
        queued, running = self.narrator_store.count_active()
        return probe, queued, running, self.is_worker_active()

    def update_prefs(self, **fields: Any) -> NarratorEndpointStatus:
        current = self.prefs_store.load()
        updates = {k: v for k, v in fields.items() if v is not None or k == "model"}
        merged_dict = {**current.model_dump(), **updates}
        raw_model = merged_dict.get("model")
        if isinstance(raw_model, str) and not raw_model.strip():
            merged_dict["model"] = None
        validate_base_url(
            str(merged_dict["base_url"]),
            allow_remote=bool(merged_dict.get("allow_remote", False)),
        )
        self.prefs_store.update(**fields)
        status, _, _, _ = self.get_status()
        return status
