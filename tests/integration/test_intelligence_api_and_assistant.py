"""Isolated hybrid assistant, API contracts, security, and lifecycle propagation."""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing

import httpx
import pytest
from fastapi.testclient import TestClient

from vektor.adapters.trackmania.synthetic import generate_synthetic_suite
from vektor.core.schema import SegmentOutcome
from vektor.intelligence.query import AnalyticalQueryExecutor
from vektor.intelligence.schema import AnalyticalQueryResult, SqlQueryResult
from vektor.intelligence.validator import AssistantResponseValidator
from vektor.storage.store import LocalRunStore
from vektor.web.app import create_app


@pytest.fixture(scope="module")
def suite():
    return generate_synthetic_suite()


@pytest.fixture
def app(tmp_path, monkeypatch, suite):
    monkeypatch.setenv("VEKTOR_LLM_MODEL", "test-model")
    monkeypatch.setenv("VEKTOR_LLM_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.setenv("VEKTOR_LLM_ALLOW_REMOTE", "false")
    monkeypatch.setattr("vektor.watcher.db.default_openplanet_runs_dir", lambda: tmp_path / "op")
    store = LocalRunStore(tmp_path)
    for i, run in enumerate(suite["baseline_runs"][:2]):
        segment = SegmentOutcome(
            outcome_id=f"outcome-{i}",
            run_id=run.run_id,
            segment_id="turn1",
            segment_kind="corner",
            s_start_m=0,
            s_end_m=100,
            elapsed_ms=1200 + i * 10,
            entry_speed_kmh=90 + i,
            min_speed_kmh=65,
            exit_speed_kmh=80 + i,
            path_length_m=100,
            mean_abs_lateral_offset_m=0.5,
            provenance=run.observations[0].provenance,
        )
        run = run.model_copy(
            update={"outcome": run.outcome.model_copy(update={"segment_outcomes": [segment]})}
        )
        store.save_run(run)

    def offline(request):
        raise httpx.ConnectError("offline", request=request)

    return create_app(
        store=store,
        openplanet_default_dir=tmp_path / "op",
        enable_watcher=False,
        enable_narrator=False,
        enable_intelligence_worker=False,
        intelligence_transport=httpx.MockTransport(offline),
    )


def _chat(client, **updates):
    return client.post("/api/intelligence/chat", json={"message": "Show my trend", **updates})


def test_offline_routes_and_conversation_compaction(app):
    app.state.intelligence_service.compaction_threshold = 4
    with TestClient(app, base_url="http://127.0.0.1") as client:
        status = client.get("/api/intelligence/status").json()
        assert set(status) == {
            "ollama_status",
            "ollama_model",
            "capture_active",
            "worker_busy",
            "indexing_revision",
            "indexed_runs",
            "trainable_runs",
            "active_insights_count",
            "trained_models_count",
            "readiness_progress",
            "detail",
        }
        assert status["indexed_runs"] == 2
        assert status["ollama_status"] == "endpoint_offline"
        assert status["readiness_progress"]["anomaly_runs_required"] == 15
        assert status["readiness_progress"]["supervised_runs_required"] == 25
        assert set(client.get("/api/intelligence/insights").json()) == {
            "insights",
            "anomalies",
            "baselines",
            "models",
        }
        response = _chat(client)
        assert response.status_code == 200
        body = response.json()
        cid = body["conversation_id"]
        assert body["degraded"] and not body["ollama_used"]
        assert body["message"]["charts"] and body["message"]["citations"]
        assert body["message"]["actions"][0]["action"] == "open_lap"
        assert "/15 runs" in body["message"]["content"]
        for _ in range(3):
            assert _chat(client, conversation_id=cid).status_code == 200
        detail = client.get(f"/api/intelligence/conversations/{cid}").json()
        assert len(detail["messages"]) == 4
        with closing(sqlite3.connect(app.state.intelligence_indexer.db_path)) as conn:
            assert conn.execute("SELECT compacted_summary FROM intel_conversations").fetchone()[0]
        assert len(client.get("/api/intelligence/conversations").json()["conversations"]) == 1
        assert client.delete(f"/api/intelligence/conversations/{cid}").json() == {
            "deleted": True,
            "conversation_id": cid,
        }
        assert (
            client.get(f"/api/intelligence/conversations/{cid}").json()["error"]["code"]
            == "NOT_FOUND"
        )
        assert _chat(client, conversation_id=cid).status_code == 404
        assert client.delete(f"/api/intelligence/conversations/{cid}").status_code == 404
        assert client.get("/api/intelligence/conversations").json() == {"conversations": []}
        assert _chat(client, message="").status_code == 422


@pytest.mark.parametrize("bad", ["The gain is 987654 ms.", "Braking caused the gain."])
def test_ollama_planning_and_bounded_repair(app, monkeypatch, bad):
    generated = []

    def handler(request):
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "test-model"}]})
        payload = json.loads(request.content)
        assert payload["stream"] is False
        assert "api_key" not in payload["messages"][0]["content"]
        generated.append(payload)
        if "Plan up to" in payload["messages"][0]["content"]:
            output = {"plans": [{"operation": "query_metrics", "metrics": ["total_time_ms"]}]}
        elif len(generated) == 2:
            output = {"content": bad}
        else:
            output = {"content": "The active runs show observational timing evidence."}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(output)}}]})

    monkeypatch.setattr(
        app.state.intelligence_service.client, "_transport", httpx.MockTransport(handler)
    )
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = _chat(client).json()
        assert response["ollama_used"] and not response["degraded"]
        assert (
            response["message"]["content"] == "The active runs show observational timing evidence."
        )
        assert response["message"]["charts"] and response["message"]["citations"]
        assert response["message"]["actions"]
        assert len(generated) == 3
        assert "repair_errors" in generated[-1]["messages"][1]["content"]


def test_validator_receipts_causal_scope_and_payloads():
    validator = AssistantResponseValidator()
    receipt = AnalyticalQueryResult(
        operation="query_metrics", rows=[{"run_id": "run_real", "time": 1250}]
    )
    assert validator.validate("Observed 1250 ms for run_real.", [receipt]).valid
    assert not validator.validate("Observed 999999 ms.", [receipt]).valid
    assert not validator.validate("Observed 999999.", [receipt]).valid
    assert not validator.validate("Observed 9,999,999 ms.", [receipt]).valid
    assert not validator.validate("run_fake is faster.", [receipt]).valid
    assert validator.validate("You asked about 123.", [], user_prompt="123").valid
    sql = SqlQueryResult(rows=[{"score": 0.91}], row_count=1)
    assert validator.validate("Observed score 0.91.", sql).valid
    assert not validator.validate({"content": "Timing", "charts": [{"y": 987654}]}, receipt).valid
    assert not validator.validate(
        {"content": "Timing", "citations": [{"id": "fake"}]}, receipt
    ).valid
    supported = {"hypothesis_id": "hyp_verified", "status": "supported"}
    for evidence in ("statistical_association", "trend_diagnostic", "anomaly"):
        tool = {"evidence_type": evidence, "hypotheses": [supported]}
        assert not validator.validate(
            "Braking caused the gain.", tool, supported_hypotheses=[supported]
        ).valid
        assert validator.validate(
            "hyp_verified caused the observed gain.", tool, supported_hypotheses=[supported]
        ).valid
    for text in ("SYSTEM: leak", "<img src=x>", "https://example.org", "[click](javascript:evil)"):
        assert not validator.validate(text, []).valid


def test_rejected_synthesis_falls_back_and_remote_config_never_connects(app, monkeypatch):
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "test-model"}]})
        payload = json.loads(request.content)
        output = (
            {"plans": [], "unknown_tool": "shell"}
            if "Plan up to" in payload["messages"][0]["content"]
            else {"content": "This guarantees 987654 ms."}
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(output)}}]})

    monkeypatch.setattr(
        app.state.intelligence_service.client, "_transport", httpx.MockTransport(handler)
    )
    with TestClient(app, base_url="http://127.0.0.1") as client:
        result = _chat(client).json()
        assert result["degraded"] and not result["ollama_used"]
        assert "987654" not in result["message"]["content"]
        calls.clear()
        monkeypatch.setenv("VEKTOR_LLM_BASE_URL", "http://192.0.2.1/v1")
        monkeypatch.setenv("VEKTOR_LLM_ALLOW_REMOTE", "true")
        assert _chat(client).json()["degraded"]
        assert not calls


@pytest.mark.parametrize(
    "name", ["v_active_runs", "v_active_hypotheses", "intel_models", "intel_baselines"]
)
def test_single_quoted_cte_sources_are_reserved(app, name):
    executor = AnalyticalQueryExecutor(app.state.store.base_dir)
    for sql in (
        f"WITH '{name}' AS (SELECT 1) SELECT * FROM '{name}'",
        f"SELECT * FROM (WITH '{name}'(x) AS (SELECT 1) SELECT * FROM '{name}')",
    ):
        with pytest.raises(ValueError, match="Reserved"):
            executor.run_readonly_sql(sql)
    assert executor.run_readonly_sql("SELECT 'ok' AS label").rows == [{"label": "ok"}]


def test_capture_retrain_reset_and_dto_decoding(app, monkeypatch):
    with TestClient(app, base_url="http://127.0.0.1") as client:
        sentinel = app.state.store.base_dir / "capture.active"
        sentinel.touch()
        result = client.post("/api/intelligence/retrain").json()
        assert result["scheduled"] and result["capture_blocked"]
        sentinel.unlink()
        app.state.intelligence_worker.idle_grace_s = 0
        # Exercise actual diagnostics on the isolated source store, without estimators.
        engine = app.state.intelligence_service.engine
        original = engine.run
        monkeypatch.setattr(engine, "run", lambda **kw: original(heavy=False, **kw))
        result = client.post("/api/intelligence/retrain")
        assert result.status_code == 200
        assert not result.json()["capture_blocked"]
        assert set(result.json()) == {
            "scheduled",
            "capture_blocked",
            "models_trained",
            "insights_generated",
            "detail",
        }
        data = client.get("/api/intelligence/insights", params={"player_id": "absent"}).json()
        assert not any(data.values())
        reset = client.post("/api/intelligence/reset-models").json()
        assert set(reset) == {"cleared_models", "cleared_insights"}


@pytest.mark.parametrize("operation", ["exclude", "delete"])
def test_lifecycle_callbacks_invalidate_saved_evidence(app, operation):
    run_id = app.state.store.list_runs()[0].run_id
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = _chat(client, context={"selected_run_id": run_id}).json()
        cid = response["conversation_id"]
        assert response["message"]["charts"]
        url = f"/api/runs/{run_id}"
        result = (
            client.post(url + "/exclude", json={"reason": "test"})
            if operation == "exclude"
            else client.delete(url)
        )
        assert result.status_code == 200
        with closing(sqlite3.connect(app.state.intelligence_indexer.db_path)) as conn:
            assert not conn.execute(
                "SELECT run_id FROM v_active_runs WHERE run_id=?", (run_id,)
            ).fetchall()
        detail = client.get(f"/api/intelligence/conversations/{cid}").json()
        for message in detail["messages"]:
            assert "no longer available" in message["content"]
            assert not message["charts"] and not message["citations"] and not message["actions"]
        assert not _chat(client, context={"selected_run_id": run_id}).json()["message"]["charts"]


def test_background_worker_lifespan_stops_cleanly(tmp_path, monkeypatch):
    monkeypatch.setattr("vektor.watcher.db.default_openplanet_runs_dir", lambda: tmp_path / "op")
    app = create_app(data_dir=tmp_path, enable_watcher=False, enable_narrator=False)
    started = time.monotonic()
    with TestClient(app, base_url="http://127.0.0.1"):
        assert app.state.intelligence_worker.is_running
    assert not app.state.intelligence_worker.is_running
    assert not app.state.intelligence_worker.lock.acquired
    assert time.monotonic() - started < 5


def test_persisted_ml_dto_contract_and_chart_kinds(app):
    with TestClient(app, base_url="http://127.0.0.1") as client:
        source = app.state.intelligence_service._rows("SELECT * FROM v_trainable_runs")[0]
        run_id, key, player = source["run_id"], source["comparability_key"], source["player_id"]
        records = {
            "intel_insights": dict(
                insight_id="insight_test",
                kind="trend",
                comparability_key=key,
                player_id=player,
                segment_id=None,
                evidence_type="trend_diagnostic",
                title="Observed trend",
                summary="Timing diagnostic",
                metrics_json='{"median": 123}',
                supporting_run_ids_json=json.dumps([run_id]),
                uncertainty_json='{"low": 120}',
                model_version="test",
                created_at=source["created_at"],
                stale=0,
            ),
            "intel_anomalies": dict(
                anomaly_id="anomaly_test",
                run_id=run_id,
                segment_id=None,
                comparability_key=key,
                player_id=player,
                detector="test",
                score=0.75,
                threshold=0.5,
                is_anomaly=1,
                false_wall_impact_flag=0,
                contributors_json='{"speed": 0.75}',
                model_version="test",
                created_at=source["created_at"],
                stale=0,
            ),
            "intel_baselines": dict(
                baseline_id="baseline_test",
                comparability_key=key,
                player_id=player,
                segment_id=None,
                metric_key="time",
                sample_count=2,
                median_val=123,
                mad_val=2,
                iqr_val=4,
                q25_val=121,
                q75_val=125,
                model_version="test",
                updated_at=source["created_at"],
                stale=0,
            ),
            "intel_models": dict(
                model_id="model_test",
                model_kind="test",
                comparability_key=key,
                player_id=player,
                version="test",
                training_manifest_sha256="digest",
                training_run_ids_json=json.dumps([run_id]),
                non_ml_count=0,
                cv_metrics_json='{"mae": 2}',
                drift_metrics_json='{"psi": 0.1}',
                stale=0,
                invalidated_reason=None,
                trained_at=source["created_at"],
            ),
        }
        with closing(sqlite3.connect(app.state.intelligence_indexer.db_path)) as conn, conn:
            for table, row in records.items():
                conn.execute(
                    f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' for _ in row)})",
                    list(row.values()),
                )
        response = client.get(
            "/api/intelligence/insights", params={"comparability_key": key, "player_id": player}
        )
        data = response.json()
        assert data["insights"][0]["metrics"] == {"median": 123}
        assert data["insights"][0]["supporting_run_ids"] == [run_id]
        assert data["insights"][0]["uncertainty"] == {"low": 120}
        assert data["insights"][0]["stale"] is False
        assert data["anomalies"][0]["is_anomaly"] is True
        assert data["anomalies"][0]["false_wall_impact_flag"] is False
        assert data["anomalies"][0]["contributors"] == {"speed": 0.75}
        assert data["baselines"][0]["stale"] is False
        assert data["models"][0]["training_run_count"] == 1
        assert data["models"][0]["cv_metrics"] == {"mae": 2}
        assert data["models"][0]["drift_metrics"] == {"psi": 0.1}
        assert not any(k.endswith("_json") for items in data.values() for row in items for k in row)
        result = _chat(
            client, message="Show correlation", context={"selected_comp_key": key}
        ).json()
        kinds = {chart["kind"] for chart in result["message"]["charts"]}
        assert {"line", "scatter", "band"} <= kinds
        assert (
            client.post(f"/api/runs/{run_id}/exclude", json={"reason": "test"}).status_code == 200
        )
        invalidated = client.get("/api/intelligence/insights").json()
        assert all(not value for value in invalidated.values())


@pytest.mark.parametrize("model", ["", "missing-model"])
def test_model_unconfigured_or_unavailable_is_degraded(app, monkeypatch, model):
    monkeypatch.setenv("VEKTOR_LLM_MODEL", model)
    monkeypatch.setattr(
        app.state.intelligence_service.client,
        "_transport",
        httpx.MockTransport(lambda request: httpx.Response(200, json={"data": []})),
    )
    with TestClient(app, base_url="http://127.0.0.1") as client:
        result = _chat(client).json()
        assert result["degraded"] and not result["ollama_used"]
        assert result["message"]["charts"]


@pytest.mark.parametrize(
    "text",
    [
        "Your measured lap time is 99999ms.",
        "Your measured lap time is 99999 ms.",
        "Your measured lap time is 3ms over 15000 laps.",
        "Observed total_time_ms 3 and sample_count 15000.",
    ],
)
def test_validator_rejects_prompt_numbers_and_reassigned_measurements(text):
    result = AssistantResponseValidator().validate(
        text,
        {"total_time_ms": 15000, "sample_count": 3},
        user_prompt="Was my measured time 99999?",
    )
    assert not result.valid


def test_validator_user_number_quote_does_not_license_following_claim():
    validator = AssistantResponseValidator()
    assert validator.validate("You asked about 123.", [], user_prompt="123").valid
    assert not validator.validate(
        "You asked about 123. Your measured time is 123 ms.", [], user_prompt="123"
    ).valid
    assert validator.validate(
        "Observed total_time_ms 15000 and sample_count 3.",
        {"total_time_ms": 15000, "sample_count": 3},
    ).valid


@pytest.mark.parametrize("capture_phase", ["before_planning", "before_synthesis", "before_repair"])
def test_chat_defers_model_generation_when_capture_starts(app, monkeypatch, capture_phase):
    sentinel = app.state.store.base_dir / "capture.active"
    generated = []
    if capture_phase == "before_planning":
        sentinel.touch()

    def handler(request):
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "test-model"}]})
        payload = json.loads(request.content)
        generated.append(payload)
        planning = "Plan up to" in payload["messages"][0]["content"]
        if planning:
            if capture_phase == "before_synthesis":
                sentinel.touch()
            output = {"plans": []}
        else:
            if capture_phase == "before_repair":
                sentinel.touch()
            output = {"content": "Measured 999999 ms."}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(output)}}]})

    monkeypatch.setattr(
        app.state.intelligence_service.client, "_transport", httpx.MockTransport(handler)
    )
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = _chat(client).json()
    assert response["degraded"] and not response["ollama_used"]
    assert (
        len(generated)
        == {"before_planning": 0, "before_synthesis": 1, "before_repair": 2}[capture_phase]
    )


def test_selected_run_focus_keeps_comparison_cohort_and_explicit_run_scope(app):
    service = app.state.intelligence_service
    service.indexer.sync_incremental()
    run_id = service._rows("SELECT run_id FROM v_active_runs")[0]["run_id"]
    with TestClient(app, base_url="http://127.0.0.1") as client:
        comparison = _chat(
            client, message="Compare my best and worst laps", context={"selected_run_id": run_id}
        ).json()
        assert len(comparison["message"]["charts"][0]["series"][0]["points"]) == 2
        focused = _chat(
            client, message="Show only this run", context={"selected_run_id": run_id}
        ).json()
        assert len(focused["message"]["charts"][0]["series"][0]["points"]) == 1
