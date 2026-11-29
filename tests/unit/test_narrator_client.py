"""Unit tests for M3 local OpenAI-compatible HTTP client & loopback privacy guard."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from vektor.narrator.client import (
    ContextBudgetError,
    EndpointOfflineError,
    LocalOpenAIClient,
    ModelUnavailableError,
    RemoteEndpointRejectedError,
    validate_base_url,
)
from vektor.narrator.models import NarratorConfig


def test_loopback_validation_and_remote_opt_in() -> None:
    assert validate_base_url("http://127.0.0.1:11434/v1/") == "http://127.0.0.1:11434/v1"
    assert validate_base_url("http://localhost:8080/v1") == "http://localhost:8080/v1"
    assert validate_base_url("http://[::1]:11434/v1") == "http://[::1]:11434/v1"
    assert validate_base_url("http://127.0.0.2:11434/v1") == "http://127.0.0.2:11434/v1"

    for bad in (
        "http://0.0.0.0:11434/v1",
        "http://192.168.1.50:11434/v1",
        "https://api.openai.com/v1",
        "http://127.0.0.1.nip.io:11434/v1",
        "ftp://127.0.0.1:11434/v1",
    ):
        with pytest.raises(RemoteEndpointRejectedError):
            validate_base_url(bad, allow_remote=False)

    # 0.0.0.0 is never a valid client endpoint even with allow_remote=True.
    with pytest.raises(RemoteEndpointRejectedError):
        validate_base_url("http://0.0.0.0:11434/v1", allow_remote=True)

    assert (
        validate_base_url("https://llm.lan.local:8443/v1/", allow_remote=True)
        == "https://llm.lan.local:8443/v1"
    )


def test_probe_status_states_and_no_remote_leak() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(
            200,
            json={"data": [{"id": "qwen2.5:7b-instruct"}, {"id": "llama3.2:3b"}]},
        )

    client = LocalOpenAIClient(transport=httpx.MockTransport(handler))

    # Remote rejected without making any HTTP call.
    remote_st = client.probe_status(
        NarratorConfig(base_url="https://api.openai.com/v1", model="gpt-4o", allow_remote=False)
    )
    assert remote_st.status_code == "remote_rejected"
    assert remote_st.endpoint_reachable is False
    assert calls == []

    # Model not configured.
    no_model_st = client.probe_status(NarratorConfig(model=None))
    assert no_model_st.status_code == "model_not_configured"
    assert no_model_st.endpoint_reachable is True
    assert no_model_st.available_models == ["qwen2.5:7b-instruct", "llama3.2:3b"]

    # Model unavailable.
    missing_st = client.probe_status(NarratorConfig(model="mistral:7b"))
    assert missing_st.status_code == "model_unavailable"
    assert missing_st.model_available is False

    # Ready.
    ready_st = client.probe_status(NarratorConfig(model="qwen2.5:7b-instruct"))
    assert ready_st.status_code == "ready"
    assert ready_st.model_available is True

    # Offline.
    def offline_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    offline_client = LocalOpenAIClient(transport=httpx.MockTransport(offline_handler))
    off_st = offline_client.probe_status(NarratorConfig(model="qwen2.5:7b-instruct"))
    assert off_st.status_code == "endpoint_offline"
    assert off_st.endpoint_reachable is False


def test_generate_structured_json_downgrade_non_streaming_and_errors() -> None:
    seen_formats: list[Any] = []
    seen_streams: list[Any] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_streams.append(body.get("stream"))
        fmt = body.get("response_format")
        seen_formats.append(fmt)
        if fmt and fmt.get("type") == "json_schema":
            return httpx.Response(400, json={"error": {"message": "json_schema unsupported"}})
        if fmt and fmt.get("type") == "json_object":
            return httpx.Response(422, json={"error": {"message": "json_object unsupported"}})
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": (
                                "<think>internal reasoning</think>\n"
                                "```json\n"
                                '{"headline":"Brake earlier","ok":true}\n'
                                "```"
                            )
                        }
                    }
                ]
            },
        )

    client = LocalOpenAIClient(transport=httpx.MockTransport(handler))
    cfg = NarratorConfig(model="llama3.2:3b", max_context_tokens=2048, max_output_tokens=512)
    result = client.generate_structured_json(
        config=cfg,
        messages=[
            {"role": "system", "content": "Return JSON."},
            {"role": "user", "content": "Summarize turn 2."},
        ],
        json_schema={"type": "object"},
    )
    assert all(s is False for s in seen_streams)
    assert len(seen_formats) == 3
    assert json.loads(result.content) == {"headline": "Brake earlier", "ok": True}
    assert result.latency_ms >= 0.0

    # Context budget check.
    huge_cfg = NarratorConfig(model="llama3.2:3b", max_context_tokens=512)
    with pytest.raises(ContextBudgetError):
        client.generate_structured_json(
            config=huge_cfg,
            messages=[{"role": "user", "content": "x" * 5000}],
            json_schema={"type": "object"},
        )

    # 404 model not found -> ModelUnavailableError.
    def missing_model_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": {"message": "model 'nope' not found"}})

    missing_client = LocalOpenAIClient(transport=httpx.MockTransport(missing_model_handler))
    with pytest.raises(ModelUnavailableError):
        missing_client.generate_structured_json(
            config=cfg,
            messages=[{"role": "user", "content": "hi"}],
            json_schema={"type": "object"},
        )

    # Timeout -> EndpointOfflineError.
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    timeout_client = LocalOpenAIClient(transport=httpx.MockTransport(timeout_handler))
    with pytest.raises(EndpointOfflineError):
        timeout_client.generate_structured_json(
            config=cfg,
            messages=[{"role": "user", "content": "hi"}],
            json_schema={"type": "object"},
        )
