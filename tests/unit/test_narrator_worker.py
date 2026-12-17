"""Unit tests for M3 async narrator worker, serial concurrency, retry, and CLI sync."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import httpx

from vektor.adapters.trackmania.synthetic import (
    build_synthetic_circuit_geometry,
    generate_synthetic_suite,
)
from vektor.narrator.client import LocalOpenAIClient
from vektor.narrator.config import NarratorPrefsStore
from vektor.narrator.db import NarratorStore
from vektor.narrator.locking import NarratorLock
from vektor.narrator.models import NarratorPrefs
from vektor.narrator.payloads import build_run_debrief_payload
from vektor.narrator.service import NarratorService
from vektor.narrator.worker import NarratorWorkerService
from vektor.pipeline import analyze_run_against_references, verify_hypothesis_on_runs
from vektor.storage.store import LocalRunStore


def _seed_store(tmp_path: Path) -> tuple[LocalRunStore, str, str]:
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
    return store, target_id, hyps[0].hypothesis_id


def _valid_debrief_json(store: LocalRunStore, run_id: str) -> str:
    payload = build_run_debrief_payload(store, run_id)
    primary = payload.attributions[0]
    hyp = payload.hypotheses[0]
    alt = next((a for a in payload.attributions if a.rank > 1), None)
    return json.dumps(
        {
            "headline": f"Loss in {primary.segment_id} ({payload.total_deficit_ms:.0f} ms gap)",
            "causal_summary": (
                f"{primary.primary_factor} in {primary.segment_id} explains "
                f"{primary.deficit_ms_median:.0f} ms of deficit."
            ),
            "priority_actions": [
                {
                    "segment_id": hyp.segment_id,
                    "hypothesis_id": hyp.hypothesis_id,
                    "attribution_id": hyp.attribution_id,
                    "action": hyp.recommended_drill,
                    "target_summary": (
                        f"{hyp.target_predicates[0].metric_key} "
                        f"{hyp.target_predicates[0].operator} "
                        f"{hyp.target_predicates[0].target_low} {hyp.target_predicates[0].unit}"
                    ),
                }
            ],
            "alternative_caveat": (
                f"Alternative factor in {alt.segment_id} ({alt.primary_factor})."
                if alt is not None
                else None
            ),
            "confidence_note": "Hypotheses remain proposed until verified on follow-up runs.",
        }
    )


def _valid_verify_json(hyp_id: str, seg_id: str, status: str, obs_ms: float | None = None) -> str:
    if status == "supported" and obs_ms is not None:
        return json.dumps(
            {
                "headline": f"SUPPORTED hypothesis in {seg_id}",
                "verdict_explanation": f"Verdict is SUPPORTED with {obs_ms:.2f} ms observed gain.",
                "evidence_breakdown": f"Hypothesis {hyp_id} passed empirical threshold.",
                "next_step": "Retain cue and move to next segment.",
                "caveat": None,
            }
        )
    return json.dumps(
        {
            "headline": f"{status.upper()} hypothesis in {seg_id}",
            "verdict_explanation": f"Status remains {status.upper()} pending follow-up runs.",
            "evidence_breakdown": f"Hypothesis {hyp_id} targets {seg_id}.",
            "next_step": "Record follow-up runs and run verify.",
            "caveat": None,
        }
    )


def test_worker_serial_concurrency_repair_fallback_and_retry_recovery(tmp_path: Path) -> None:
    store, run_id, hyp_id = _seed_store(tmp_path)
    prefs_store = NarratorPrefsStore(store.base_dir)
    prefs_store.save(NarratorPrefs(model="qwen2.5:7b"))
    ndb = NarratorStore(store.base_dir)
    lock = NarratorLock(store.base_dir / "narrator.lock", mode="ui")

    active_calls = 0
    max_active_calls = 0
    call_lock = threading.Lock()
    mode = "repair_then_ok"

    valid_run_str = _valid_debrief_json(store, run_id)
    hyp_payload_seg = store.load_hypothesis(hyp_id).segment_id
    valid_hyp_str = _valid_verify_json(hyp_id, hyp_payload_seg, "proposed")

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal active_calls, max_active_calls
        if mode == "offline":
            raise httpx.ConnectError("offline", request=request)
        with call_lock:
            active_calls += 1
            max_active_calls = max(max_active_calls, active_calls)
        try:
            time.sleep(0.04)
            body = json.loads(request.content.decode("utf-8"))
            msgs = body["messages"]
            user_txt = "\n".join(m["content"] for m in msgs)
            if mode == "always_bad":
                content = json.dumps(
                    {
                        "headline": "Bad segment seg_99_fake",
                        "causal_summary": "Invented 999 km/h speed loss.",
                        "priority_actions": [
                            {
                                "segment_id": "seg_99_fake",
                                "action": "Drive faster everywhere.",
                                "target_summary": "999 km/h",
                            }
                        ],
                        "alternative_caveat": None,
                        "confidence_note": "100% certain.",
                    }
                )
            elif "hypothesis_verify" in user_txt or (
                f'"{hyp_id}"' in user_txt and "run_debrief" not in user_txt
            ):
                content = valid_hyp_str
            elif mode == "repair_then_ok" and "previous JSON failed" not in user_txt:
                # Force 1 repair attempt first.
                content = '{"headline":"Bad seg_99_fake","causal_summary":"Lost 999 km/h."}'
            else:
                content = valid_run_str
            return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})
        finally:
            with call_lock:
                active_calls -= 1

    client = LocalOpenAIClient(transport=httpx.MockTransport(handler))
    worker = NarratorWorkerService(
        run_store=store,
        narrator_store=ndb,
        prefs_store=prefs_store,
        client=client,
        lock=lock,
    )
    svc = NarratorService(
        run_store=store,
        narrator_store=ndb,
        prefs_store=prefs_store,
        client=client,
        worker=worker,
    )

    worker.start()
    try:
        # Submit two jobs simultaneously -> strictly serial execution (max_concurrency=1).
        r1, c1 = svc.enqueue_run_debrief(run_id)
        r2, c2 = svc.enqueue_hypothesis_verify(hyp_id)
        assert c1 is True and c2 is True

        # Wait for both to finish.
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            cur1 = svc.get_narration(r1.narration_id)
            cur2 = svc.get_narration(r2.narration_id)
            if cur1 and cur2 and cur1.status == "ready" and cur2.status == "ready":
                break
            time.sleep(0.02)

        final1 = svc.get_narration(r1.narration_id)
        final2 = svc.get_narration(r2.narration_id)
        assert final1 is not None
        assert final1.status == "ready", f"{final1.error_code}: {final1.error_message}"
        assert final1.grounding is not None and final1.grounding.repair_attempted is True
        assert final1.attempt_count == 2
        assert final2 is not None
        assert final2.status == "ready", f"{final2.error_code}: {final2.error_message}"
        assert max_active_calls == 1

        # Verification updates hypothesis -> earlier hypothesis narration becomes stale.
        complied = [r for r in store.list_runs(is_reference=False) if "complied" in r.run_id]
        verify_hypothesis_on_runs(
            store,
            hypothesis_id=hyp_id,
            followup_run_ids=[r.run_id for r in complied],
        )
        stale_check = svc.get_narration(r2.narration_id)
        assert stale_check is not None and stale_check.is_stale is True

        # Persistent invalid output -> status='fallback' (retryable).
        mode = "always_bad"
        r_fb, _ = svc.enqueue_run_debrief(run_id, force=True)
        fb_done = svc.wait_for_terminal(r_fb.narration_id, timeout_s=5.0)
        assert fb_done.status == "fallback"
        assert fb_done.grounding is not None and fb_done.grounding.fallback_used is True
        assert "Total run gap" in fb_done.rendered_markdown

        # Offline endpoint -> status='unavailable' (retryable), then recovery -> 'ready'.
        mode = "offline"
        r_off, created_off = svc.enqueue_run_debrief(run_id)
        assert created_off is True  # fallback was retryable!
        off_done = svc.wait_for_terminal(r_off.narration_id, timeout_s=5.0)
        assert off_done.status == "unavailable"

        mode = "clean"
        r_ok, created_ok = svc.enqueue_run_debrief(run_id)
        assert created_ok is True  # unavailable was retryable!
        ok_done = svc.wait_for_terminal(r_ok.narration_id, timeout_s=5.0)
        assert ok_done.status == "ready"
    finally:
        worker.stop()


def test_cli_sync_temporary_worker_no_wait_and_shutdown_cancel(tmp_path: Path) -> None:
    store, run_id, _hyp_id = _seed_store(tmp_path)
    prefs_store = NarratorPrefsStore(store.base_dir)
    prefs_store.save(NarratorPrefs(model="qwen2.5:7b"))
    ndb = NarratorStore(store.base_dir)

    valid_run_str = _valid_debrief_json(store, run_id)
    started_event = threading.Event()
    allow_finish = threading.Event()

    def slow_or_fast_handler(request: httpx.Request) -> httpx.Response:
        started_event.set()
        allow_finish.wait(timeout=2.0)
        return httpx.Response(200, json={"choices": [{"message": {"content": valid_run_str}}]})

    client = LocalOpenAIClient(transport=httpx.MockTransport(slow_or_fast_handler))
    svc = NarratorService(
        run_store=store,
        narrator_store=ndb,
        prefs_store=prefs_store,
        client=client,
    )

    # M3-CLI-01: --no-wait without live worker reports background_worker_active=False.
    queued_rec, created, bg_active = svc.enqueue_with_worker_info(
        scope="run_debrief", target_id=run_id
    )
    assert created is True
    assert queued_rec.status == "queued"
    assert bg_active is False

    # M3-CLI-01: normal CLI sync spawns temporary worker, runs job, stops worker & frees lock.
    allow_finish.set()
    rec_done = svc.narrate_sync(scope="run_debrief", target_id=run_id)
    assert rec_done.status == "ready"
    assert NarratorLock.inspect_owner(store.base_dir / "narrator.lock") is None

    # Shutdown cancellation during an in-flight call cleanly transitions running -> failed.
    allow_finish.clear()
    started_event.clear()
    lock = NarratorLock(store.base_dir / "narrator.lock", mode="ui")
    worker = NarratorWorkerService(
        run_store=store,
        narrator_store=ndb,
        prefs_store=prefs_store,
        client=client,
        lock=lock,
    )
    svc_w = NarratorService(
        run_store=store,
        narrator_store=ndb,
        prefs_store=prefs_store,
        client=client,
        worker=worker,
    )
    worker.start()
    r_slow, _ = svc_w.enqueue_run_debrief(run_id, force=True)
    assert started_event.wait(timeout=3.0)
    # A bounded shutdown must retain ownership while an uninterruptible mock call
    # is still in flight; releasing it would allow a second worker to race it.
    assert worker.stop(timeout_s=0.01) is False
    assert NarratorLock.inspect_owner(store.base_dir / "narrator.lock") is not None
    allow_finish.set()
    assert worker.stop(timeout_s=3.0) is True
    after_stop = ndb.get_narration(r_slow.narration_id)
    assert after_stop is not None and after_stop.status == "failed"
    assert NarratorLock.inspect_owner(store.base_dir / "narrator.lock") is None


def test_cli_sync_uses_live_ui_worker_when_lock_held(tmp_path: Path) -> None:
    store, run_id, _hyp_id = _seed_store(tmp_path)
    prefs_store = NarratorPrefsStore(store.base_dir)
    prefs_store.save(NarratorPrefs(model="qwen2.5:7b"))
    ndb = NarratorStore(store.base_dir)
    valid_run_str = _valid_debrief_json(store, run_id)

    client = LocalOpenAIClient(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(
                200, json={"choices": [{"message": {"content": valid_run_str}}]}
            )
        )
    )
    ui_lock = NarratorLock(store.base_dir / "narrator.lock", mode="ui")
    ui_worker = NarratorWorkerService(
        run_store=store,
        narrator_store=ndb,
        prefs_store=prefs_store,
        client=client,
        lock=ui_lock,
        poll_interval_s=0.05,
    )
    cli_svc = NarratorService(
        run_store=store,
        narrator_store=ndb,
        prefs_store=prefs_store,
        client=client,
    )
    assert ui_worker.start() is True
    try:
        assert cli_svc.is_worker_active() is True
        done = cli_svc.narrate_sync(scope="run_debrief", target_id=run_id, timeout_s=5.0)
        assert done.status == "ready"
        owner = NarratorLock.inspect_owner(store.base_dir / "narrator.lock")
        assert owner is not None and owner.mode == "ui"
    finally:
        ui_worker.stop()


def test_ui_lazy_worker_recovery_after_startup_lock_busy_and_cli_handoff(tmp_path: Path) -> None:
    store, run_id, hyp_id = _seed_store(tmp_path)
    prefs_store = NarratorPrefsStore(store.base_dir)
    prefs_store.save(NarratorPrefs(model="qwen2.5:7b"))
    ndb = NarratorStore(store.base_dir)
    valid_run_str = _valid_debrief_json(store, run_id)
    hyp_seg = store.load_hypothesis(hyp_id).segment_id
    valid_hyp_str = _valid_verify_json(hyp_id, hyp_seg, "proposed")

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        user_txt = "\n".join(m["content"] for m in body["messages"])
        content = (
            valid_hyp_str
            if ("hypothesis_verify" in user_txt or "m3_hypothesis_verify_v1" in user_txt)
            else valid_run_str
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    client = LocalOpenAIClient(transport=httpx.MockTransport(handler))

    # 1. Temporary CLI holds narrator.lock at UI start -> ui_worker.start() returns False.
    temp_cli_lock = NarratorLock(store.base_dir / "narrator.lock", mode="cli")
    assert temp_cli_lock.acquire() is True
    ui_lock = NarratorLock(store.base_dir / "narrator.lock", mode="ui")
    ui_worker = NarratorWorkerService(
        run_store=store,
        narrator_store=ndb,
        prefs_store=prefs_store,
        client=client,
        lock=ui_lock,
        poll_interval_s=0.05,
    )
    ui_svc = NarratorService(
        run_store=store,
        narrator_store=ndb,
        prefs_store=prefs_store,
        client=client,
        worker=ui_worker,
    )
    assert ui_worker.start() is False
    temp_cli_lock.release()

    # Once CLI lock is released, ui_svc.enqueue_run_debrief recovers ui_worker lazily.
    try:
        rec, created = ui_svc.enqueue_run_debrief(run_id)
        assert created is True
        done = ui_svc.wait_for_terminal(rec.narration_id, timeout_s=5.0)
        assert done.status == "ready"
        assert ui_worker.is_running is True
    finally:
        ui_worker.stop()

    # 2. Overlapping CLI narrate_sync when another worker stops mid-wait still finishes.
    stopper_lock = NarratorLock(store.base_dir / "narrator.lock", mode="cli")
    assert stopper_lock.acquire() is True

    def _release_soon() -> None:
        time.sleep(0.3)
        stopper_lock.release()

    t_rel = threading.Thread(target=_release_soon, daemon=True)
    t_rel.start()
    cli_svc = NarratorService(
        run_store=store,
        narrator_store=ndb,
        prefs_store=prefs_store,
        client=client,
    )
    rec_h = cli_svc.narrate_sync(
        scope="hypothesis_verify", target_id=hyp_id, force=True, timeout_s=5.0
    )
    assert rec_h.status == "ready"
    assert NarratorLock.inspect_owner(store.base_dir / "narrator.lock") is None
