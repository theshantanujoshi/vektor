"""Unit tests for M3 narrator foundation: config, payloads, SHA-256 cache, lock, and WAL DB."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from vektor.adapters.trackmania.synthetic import (
    build_synthetic_circuit_geometry,
    generate_synthetic_suite,
)
from vektor.narrator.config import NarratorPrefsStore, resolve_narrator_config
from vektor.narrator.db import NarratorStore
from vektor.narrator.locking import NarratorLock
from vektor.narrator.models import (
    PROMPT_VERSION,
    VALIDATOR_VERSION,
    NarratorConfig,
    NarratorPrefs,
)
from vektor.narrator.payloads import (
    RunNotAnalyzedError,
    build_hypothesis_verify_payload,
    build_run_debrief_payload,
    compute_input_hash,
    render_deterministic_fallback,
)
from vektor.pipeline import analyze_run_against_references, verify_hypothesis_on_runs
from vektor.storage.store import LocalRunStore


def _seed_analyzed_and_verified(tmp_path: Path) -> tuple[LocalRunStore, str, str]:
    store = LocalRunStore(tmp_path / "home")
    suite = generate_synthetic_suite()
    refs = suite["refs"]
    base_runs = suite["baseline_runs"]
    complied_runs = suite["complied_runs"]
    spec = suite["spec"]
    track = build_synthetic_circuit_geometry(spec, refs)  # type: ignore[arg-type]

    for r in refs:  # type: ignore[attr-defined]
        store.save_run(r)
    for b in base_runs:  # type: ignore[attr-defined]
        store.save_run(b)
    target_id = base_runs[-1].run_id  # type: ignore[index]
    _report, hyps = analyze_run_against_references(
        store,
        player_run_id=target_id,
        reference_run_ids=[r.run_id for r in refs],  # type: ignore[attr-defined]
        track_geometry=track,
    )
    for c in complied_runs:  # type: ignore[attr-defined]
        store.save_run(c)
    hyp_id = hyps[0].hypothesis_id
    return store, target_id, hyp_id


def test_narrator_prefs_and_config_precedence(tmp_path: Path) -> None:
    prefs_store = NarratorPrefsStore(tmp_path)
    default_cfg = resolve_narrator_config(prefs_store, environ={})
    assert default_cfg.provider == "openai_compatible"
    assert default_cfg.base_url == "http://127.0.0.1:11434/v1"
    assert default_cfg.model is None
    assert default_cfg.allow_remote is False
    assert default_cfg.timeout_s == 45.0
    assert default_cfg.max_context_tokens == 3072
    assert default_cfg.max_output_tokens == 768

    prefs_store.save(
        NarratorPrefs(
            base_url="http://127.0.0.1:8080/v1",
            model="qwen2.5:7b-instruct",
            timeout_s=30.0,
        )
    )
    from_prefs = resolve_narrator_config(prefs_store, environ={})
    assert from_prefs.base_url == "http://127.0.0.1:8080/v1"
    assert from_prefs.model == "qwen2.5:7b-instruct"
    assert from_prefs.timeout_s == 30.0

    from_env = resolve_narrator_config(
        prefs_store,
        environ={
            "VEKTOR_LLM_MODEL": "llama3.1:8b",
            "VEKTOR_LLM_TIMEOUT_S": "60",
            "VEKTOR_LLM_ALLOW_REMOTE": "false",
        },
    )
    assert from_env.model == "llama3.1:8b"
    assert from_env.timeout_s == 60.0

    overridden = resolve_narrator_config(
        prefs_store,
        overrides={"model": "mistral:7b", "timeout_s": 25.0},
        environ={"VEKTOR_LLM_MODEL": "llama3.1:8b"},
    )
    assert overridden.model == "mistral:7b"
    assert overridden.timeout_s == 25.0


def test_canonical_payloads_and_cache_hash_invalidation(tmp_path: Path) -> None:
    store, run_id, hyp_id = _seed_analyzed_and_verified(tmp_path)

    # Unanalyzed run must raise RunNotAnalyzedError cleanly.
    un_run = store.list_runs(is_reference=False)[0]
    with pytest.raises(RunNotAnalyzedError, match="no persisted attributions"):
        build_run_debrief_payload(store, un_run.run_id)

    with pytest.raises(KeyError):
        build_run_debrief_payload(store, "missing_run_id")

    payload = build_run_debrief_payload(store, run_id)
    dumped = payload.model_dump(mode="json")
    raw_json = json.dumps(dumped)
    assert "observations" not in raw_json
    assert payload.run_id == run_id
    assert payload.total_deficit_ms > 500.0
    assert len(payload.attributions) >= 1
    assert len(payload.hypotheses) >= 1
    assert len(raw_json) < 12000

    h_before = compute_input_hash(
        scope="run_debrief",
        target_id=run_id,
        payload=payload,
        prompt_version=PROMPT_VERSION,
        validator_version=VALIDATOR_VERSION,
        model_id="qwen2.5:7b",
    )
    h_same = compute_input_hash(
        scope="run_debrief",
        target_id=run_id,
        payload=payload,
        prompt_version=PROMPT_VERSION,
        validator_version=VALIDATOR_VERSION,
        model_id="qwen2.5:7b",
    )
    assert h_before == h_same

    assert h_before != compute_input_hash(
        scope="run_debrief",
        target_id=run_id,
        payload=payload,
        prompt_version=PROMPT_VERSION,
        validator_version=VALIDATOR_VERSION,
        model_id="llama3.2:3b",
    )
    assert h_before != compute_input_hash(
        scope="run_debrief",
        target_id=run_id,
        payload=payload,
        prompt_version="m3.v2",
        validator_version=VALIDATOR_VERSION,
        model_id="qwen2.5:7b",
    )

    # Verify hypothesis payload before and after verification -> hash MUST change.
    hyp_payload_before = build_hypothesis_verify_payload(store, hyp_id)
    assert hyp_payload_before.status == "proposed"
    hh_before = compute_input_hash(
        scope="hypothesis_verify",
        target_id=hyp_id,
        payload=hyp_payload_before,
        prompt_version=PROMPT_VERSION,
        validator_version=VALIDATOR_VERSION,
        model_id="qwen2.5:7b",
    )

    complied = [r for r in store.list_runs(is_reference=False) if "complied" in r.run_id]
    verify_hypothesis_on_runs(
        store,
        hypothesis_id=hyp_id,
        followup_run_ids=[r.run_id for r in complied],
    )
    hyp_payload_after = build_hypothesis_verify_payload(store, hyp_id)
    assert hyp_payload_after.status == "supported"
    assert hyp_payload_after.observed_effect_ms is not None
    assert hyp_payload_after.baseline_noise_95_ms is not None
    assert hyp_payload_after.minimum_practical_effect_ms is not None
    hh_after = compute_input_hash(
        scope="hypothesis_verify",
        target_id=hyp_id,
        payload=hyp_payload_after,
        prompt_version=PROMPT_VERSION,
        validator_version=VALIDATOR_VERSION,
        model_id="qwen2.5:7b",
    )
    assert hh_before != hh_after

    fb = render_deterministic_fallback("run_debrief", payload, reason="endpoint offline")
    assert "Total run gap" in fb
    fb_hyp = render_deterministic_fallback(
        "hypothesis_verify", hyp_payload_after, reason="endpoint offline"
    )
    assert "SUPPORTED" in fb_hyp


def test_narrator_db_single_flight_retryability_wal_and_lock(tmp_path: Path) -> None:
    store, run_id, _hyp_id = _seed_analyzed_and_verified(tmp_path)
    payload = build_run_debrief_payload(store, run_id)
    cfg = NarratorConfig(model="qwen2.5:7b")
    input_hash = compute_input_hash(
        scope="run_debrief",
        target_id=run_id,
        payload=payload,
        prompt_version=PROMPT_VERSION,
        validator_version=VALIDATOR_VERSION,
        model_id=cfg.model or "__unconfigured__",
    )

    ndb = NarratorStore(store.base_dir)
    assert ndb.db_path.name == "narrator.db"
    assert ndb.db_path.exists()

    # Single-flight enqueue: first creates queued; second reuses active queued row.
    rec1, created1 = ndb.enqueue_or_reuse(
        scope="run_debrief",
        target_id=run_id,
        comparability_key=payload.comparability_key,
        input_hash=input_hash,
        prompt_version=PROMPT_VERSION,
        validator_version=VALIDATOR_VERSION,
        model_id="qwen2.5:7b",
        base_url=cfg.base_url,
        payload_json=payload.model_dump_json(),
        deterministic_markdown="fallback md",
    )
    rec2, created2 = ndb.enqueue_or_reuse(
        scope="run_debrief",
        target_id=run_id,
        comparability_key=payload.comparability_key,
        input_hash=input_hash,
        prompt_version=PROMPT_VERSION,
        validator_version=VALIDATOR_VERSION,
        model_id="qwen2.5:7b",
        base_url=cfg.base_url,
        payload_json=payload.model_dump_json(),
        deterministic_markdown="fallback md",
    )
    assert created1 is True
    assert created2 is False
    assert rec1.narration_id == rec2.narration_id

    # Claim atomically -> running; recover_orphaned_jobs recovers stale running -> failed.
    claimed = ndb.claim_next_queued()
    assert claimed is not None and claimed.narration_id == rec1.narration_id
    assert claimed.status == "running"
    assert ndb.claim_next_queued() is None

    recovered = ndb.recover_orphaned_jobs()
    assert recovered == 1
    after_recover = ndb.get_narration(rec1.narration_id)
    assert after_recover is not None and after_recover.status == "failed"
    assert after_recover.error_code == "WORKER_INTERRUPTED"

    # M3-STATUS-01: failed / unavailable / fallback are retryable; ready is reused.
    for non_ready in ("failed", "unavailable", "fallback"):
        rec_r, created_r = ndb.enqueue_or_reuse(
            scope="run_debrief",
            target_id=run_id,
            comparability_key=payload.comparability_key,
            input_hash=input_hash,
            prompt_version=PROMPT_VERSION,
            validator_version=VALIDATOR_VERSION,
            model_id="qwen2.5:7b",
            base_url=cfg.base_url,
            payload_json=payload.model_dump_json(),
            deterministic_markdown="fallback md",
        )
        assert created_r is True
        claimed_r = ndb.claim_next_queued()
        assert claimed_r is not None
        ndb.complete_narration(
            claimed_r.narration_id,
            status=non_ready,
            rendered_markdown="fallback md",
            deterministic_markdown="fallback md",
            error_code=non_ready.upper(),
            error_message="test",
        )
        # Re-enqueueing after non_ready creates a fresh job.
        rec_next, created_next = ndb.enqueue_or_reuse(
            scope="run_debrief",
            target_id=run_id,
            comparability_key=payload.comparability_key,
            input_hash=input_hash,
            prompt_version=PROMPT_VERSION,
            validator_version=VALIDATOR_VERSION,
            model_id="qwen2.5:7b",
            base_url=cfg.base_url,
            payload_json=payload.model_dump_json(),
            deterministic_markdown="fallback md",
        )
        assert created_next is True
        assert rec_next.narration_id != rec_r.narration_id
        c2 = ndb.claim_next_queued()
        assert c2 is not None
        ndb.complete_narration(
            c2.narration_id,
            status="ready",
            rendered_markdown="# Grounded",
            deterministic_markdown="fallback md",
        )
        # Now ready IS a cache hit unless force=True.
        cached, created_cached = ndb.enqueue_or_reuse(
            scope="run_debrief",
            target_id=run_id,
            comparability_key=payload.comparability_key,
            input_hash=input_hash,
            prompt_version=PROMPT_VERSION,
            validator_version=VALIDATOR_VERSION,
            model_id="qwen2.5:7b",
            base_url=cfg.base_url,
            payload_json=payload.model_dump_json(),
            deterministic_markdown="fallback md",
        )
        assert created_cached is False
        assert cached.narration_id == c2.narration_id

        forced, created_forced = ndb.enqueue_or_reuse(
            scope="run_debrief",
            target_id=run_id,
            comparability_key=payload.comparability_key,
            input_hash=input_hash,
            prompt_version=PROMPT_VERSION,
            validator_version=VALIDATOR_VERSION,
            model_id="qwen2.5:7b",
            base_url=cfg.base_url,
            payload_json=payload.model_dump_json(),
            deterministic_markdown="fallback md",
            force=True,
        )
        assert created_forced is True
        c3 = ndb.claim_next_queued()
        assert c3 is not None
        ndb.complete_narration(
            c3.narration_id,
            status=non_ready,
            rendered_markdown="fallback md",
            deterministic_markdown="fallback md",
        )

    # WAL concurrent read/write safety + NarratorLock mutual exclusion.
    errors: list[Exception] = []

    def _reader() -> None:
        try:
            for _ in range(20):
                items = ndb.list_for_target("run_debrief", run_id)
                assert len(items) >= 1
        except Exception as exc:
            errors.append(exc)

    def _writer() -> None:
        try:
            for idx in range(10):
                ndb.enqueue_or_reuse(
                    scope="run_debrief",
                    target_id=run_id,
                    comparability_key=payload.comparability_key,
                    input_hash=f"hash_{idx}",
                    prompt_version=PROMPT_VERSION,
                    validator_version=VALIDATOR_VERSION,
                    model_id="qwen2.5:7b",
                    base_url=cfg.base_url,
                    payload_json=payload.model_dump_json(),
                    deterministic_markdown="fallback md",
                )
        except Exception as exc:
            errors.append(exc)

    t1 = threading.Thread(target=_reader)
    t2 = threading.Thread(target=_writer)
    t1.start()
    t2.start()
    t1.join(timeout=10.0)
    t2.join(timeout=10.0)
    assert not errors

    lock_path = store.base_dir / "narrator.lock"
    l1 = NarratorLock(lock_path, mode="ui")
    l2 = NarratorLock(lock_path, mode="cli")
    assert l1.acquire() is True
    try:
        assert l2.acquire() is False
        owner = NarratorLock.inspect_owner(lock_path)
        assert owner is not None and owner.mode == "ui"
    finally:
        l1.release()
    assert l2.acquire() is True
    l2.release()
    assert NarratorLock.inspect_owner(lock_path) is None
