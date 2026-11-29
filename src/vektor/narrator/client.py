"""Loopback-guarded OpenAI-compatible HTTP client for local LLM narration (M3)."""

from __future__ import annotations

import contextlib
import ipaddress
import re
import threading
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from vektor.narrator.models import EndpointProbeStatus, NarratorConfig, NarratorEndpointStatus

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*\n?(.*?)\n?```$", re.IGNORECASE | re.DOTALL)


class RemoteEndpointRejectedError(ValueError):
    """Raised when base_url is non-loopback without explicit allow_remote=True."""


class EndpointOfflineError(RuntimeError):
    """Raised when the configured local LLM endpoint cannot be reached or times out."""


class ModelUnavailableError(RuntimeError):
    """Raised when the configured model is missing or not loaded on the endpoint."""


class ContextBudgetError(ValueError):
    """Raised when canonical prompt exceeds configured max_context_tokens budget."""


@dataclass(frozen=True)
class GenerationResult:
    """Raw structured response metadata from non-streaming /v1/chat/completions."""

    content: str
    latency_ms: float
    response_format_used: str


def validate_base_url(base_url: str, *, allow_remote: bool = False) -> str:
    """Validate OpenAI-compatible base URL and enforce loopback-only default privacy."""
    cleaned = base_url.strip()
    parts = urlsplit(cleaned)
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        raise RemoteEndpointRejectedError(
            f"Invalid LLM base_url '{base_url}': expected http(s)://host[:port]/v1."
        )
    host = parts.hostname.lower().rstrip(".")
    if host == "0.0.0.0":
        raise RemoteEndpointRejectedError(
            "Wildcard host 0.0.0.0 is not permitted as a narrator client endpoint."
        )

    is_loopback = host == "localhost"
    if not is_loopback:
        try:
            addr = ipaddress.ip_address(host)
            is_loopback = bool(
                addr.is_loopback
                or (getattr(addr, "ipv4_mapped", None) is not None and addr.ipv4_mapped.is_loopback)
            )
        except ValueError:
            is_loopback = False

    if not is_loopback and not allow_remote:
        raise RemoteEndpointRejectedError(
            f"Non-loopback endpoint '{base_url}' rejected by local-first privacy guard. "
            "Enable explicit allow_remote opt-in to override."
        )
    return cleaned.rstrip("/")


def _clean_model_json_text(raw: str) -> str:
    stripped = _THINK_BLOCK_RE.sub("", raw).strip()
    fence_match = _CODE_FENCE_RE.match(stripped)
    if fence_match:
        stripped = fence_match.group(1).strip()
    return stripped


def _model_matches_available(model_id: str, available: list[str]) -> bool:
    if model_id in available:
        return True
    return bool(":" not in model_id and f"{model_id}:latest" in available)


class LocalOpenAIClient:
    """Non-streaming OpenAI-compatible client for Ollama, llama-server, and LM Studio."""

    def __init__(self, *, transport: httpx.BaseTransport | None = None) -> None:
        self._transport = transport
        self._lock = threading.Lock()
        self._active_clients: set[httpx.Client] = set()

    def close_active(self) -> None:
        """Abort any in-flight HTTP client connections during worker shutdown."""
        with self._lock:
            clients = list(self._active_clients)
        for client in clients:
            with contextlib.suppress(Exception):
                client.close()

    def _headers(self, config: NarratorConfig) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if config.api_key:
            headers["Authorization"] = f"Bearer {config.api_key}"
        return headers

    def _new_client(self, timeout_s: float) -> httpx.Client:
        return httpx.Client(timeout=timeout_s, transport=self._transport)

    def probe_status(self, config: NarratorConfig) -> NarratorEndpointStatus:
        """Check endpoint reachability and /v1/models availability without failing."""
        model_id = config.model.strip() if config.model and config.model.strip() else None
        try:
            clean_url = validate_base_url(config.base_url, allow_remote=config.allow_remote)
        except RemoteEndpointRejectedError as exc:
            return NarratorEndpointStatus(
                base_url=config.base_url,
                allow_remote=config.allow_remote,
                endpoint_reachable=False,
                model_configured=model_id is not None,
                model_id=model_id,
                model_available=False,
                available_models=[],
                status_code="remote_rejected",
                detail=str(exc),
                timeout_s=config.timeout_s,
                max_context_tokens=config.max_context_tokens,
                max_output_tokens=config.max_output_tokens,
                temperature=config.temperature,
            )

        probe_timeout = min(5.0, float(config.timeout_s))
        try:
            with self._new_client(probe_timeout) as client:
                resp = client.get(f"{clean_url}/models", headers=self._headers(config))
            if resp.status_code >= 400:
                return NarratorEndpointStatus(
                    base_url=clean_url,
                    allow_remote=config.allow_remote,
                    endpoint_reachable=False,
                    model_configured=model_id is not None,
                    model_id=model_id,
                    model_available=False,
                    available_models=[],
                    status_code="endpoint_offline",
                    detail=f"GET {clean_url}/models returned HTTP {resp.status_code}.",
                    timeout_s=config.timeout_s,
                    max_context_tokens=config.max_context_tokens,
                    max_output_tokens=config.max_output_tokens,
                    temperature=config.temperature,
                )
            body = resp.json()
            raw_models = body.get("data", []) if isinstance(body, dict) else []
            available = [
                str(m["id"])
                for m in raw_models
                if isinstance(m, dict) and isinstance(m.get("id"), str) and m["id"].strip()
            ]
        except (httpx.HTTPError, ValueError) as exc:
            return NarratorEndpointStatus(
                base_url=clean_url,
                allow_remote=config.allow_remote,
                endpoint_reachable=False,
                model_configured=model_id is not None,
                model_id=model_id,
                model_available=False,
                available_models=[],
                status_code="endpoint_offline",
                detail=f"Local LLM endpoint unreachable at {clean_url}: {exc}",
                timeout_s=config.timeout_s,
                max_context_tokens=config.max_context_tokens,
                max_output_tokens=config.max_output_tokens,
                temperature=config.temperature,
            )

        status_code: EndpointProbeStatus
        model_available = False
        if model_id is None:
            status_code = "model_not_configured"
            detail = (
                f"Endpoint reachable ({len(available)} model(s)); "
                "configure a local model to generate narrations."
            )
        elif _model_matches_available(model_id, available):
            status_code = "ready"
            model_available = True
            detail = f"Endpoint reachable and model '{model_id}' is available."
        else:
            status_code = "model_unavailable"
            detail = (
                f"Endpoint reachable at {clean_url}, but model '{model_id}' "
                "was not found in /v1/models."
            )

        return NarratorEndpointStatus(
            base_url=clean_url,
            allow_remote=config.allow_remote,
            endpoint_reachable=True,
            model_configured=model_id is not None,
            model_id=model_id,
            model_available=model_available,
            available_models=available,
            status_code=status_code,
            detail=detail,
            timeout_s=config.timeout_s,
            max_context_tokens=config.max_context_tokens,
            max_output_tokens=config.max_output_tokens,
            temperature=config.temperature,
        )

    def generate_structured_json(
        self,
        *,
        config: NarratorConfig,
        messages: list[dict[str, str]],
        json_schema: dict[str, Any],
        cancel_event: threading.Event | None = None,
    ) -> GenerationResult:
        """Call non-streaming /v1/chat/completions (M3-RUNTIME-01) with JSON mode fallback."""
        clean_url = validate_base_url(config.base_url, allow_remote=config.allow_remote)
        model_id = config.model.strip() if config.model and config.model.strip() else None
        if model_id is None:
            raise ModelUnavailableError("No local narrator model configured.")

        if cancel_event is not None and cancel_event.is_set():
            raise EndpointOfflineError("Narration request cancelled.")

        prompt_chars = sum(len(m.get("content", "")) for m in messages)
        est_tokens = prompt_chars / 3.5
        if est_tokens + config.max_output_tokens > config.max_context_tokens:
            raise ContextBudgetError(
                f"Estimated prompt tokens ({est_tokens:.0f}) plus max_output_tokens "
                f"({config.max_output_tokens}) exceeds max_context_tokens "
                f"({config.max_context_tokens})."
            )

        format_candidates: list[tuple[str, dict[str, Any] | None]] = [
            (
                "json_schema",
                {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "vektor_narration",
                        "strict": True,
                        "schema": json_schema,
                    },
                },
            ),
            ("json_object", {"type": "json_object"}),
            ("prompt_json", None),
        ]

        client = self._new_client(config.timeout_s)
        with self._lock:
            self._active_clients.add(client)

        t0 = time.perf_counter()
        try:
            for mode_name, response_format in format_candidates:
                if cancel_event is not None and cancel_event.is_set():
                    raise EndpointOfflineError("Narration request cancelled.")

                body: dict[str, Any] = {
                    "model": model_id,
                    "messages": messages,
                    "temperature": config.temperature,
                    "max_tokens": config.max_output_tokens,
                    "stream": False,
                }
                if response_format is not None:
                    body["response_format"] = response_format

                try:
                    resp = client.post(
                        f"{clean_url}/chat/completions",
                        headers=self._headers(config),
                        json=body,
                    )
                except httpx.HTTPError as exc:
                    raise EndpointOfflineError(
                        f"Local LLM request failed at {clean_url}: {exc}"
                    ) from exc

                if resp.status_code == 404:
                    raise ModelUnavailableError(
                        f"Model '{model_id}' not found on {clean_url} (HTTP 404)."
                    )

                if resp.status_code in (400, 422):
                    err_text = resp.text.lower()
                    if "model" in err_text and ("not found" in err_text or "unknown" in err_text):
                        raise ModelUnavailableError(
                            f"Model '{model_id}' unavailable on {clean_url}: {resp.text[:240]}"
                        )
                    if response_format is not None:
                        continue
                    raise EndpointOfflineError(
                        f"Endpoint rejected /chat/completions request (HTTP {resp.status_code}): "
                        f"{resp.text[:240]}"
                    )

                if resp.status_code >= 500:
                    raise EndpointOfflineError(
                        f"Local LLM endpoint error HTTP {resp.status_code}: {resp.text[:240]}"
                    )
                if resp.status_code >= 400:
                    raise EndpointOfflineError(
                        f"Unexpected HTTP {resp.status_code} from {clean_url}: {resp.text[:240]}"
                    )

                try:
                    data = resp.json()
                    raw_content = str(data["choices"][0]["message"]["content"])
                except (ValueError, KeyError, IndexError, TypeError) as exc:
                    raise EndpointOfflineError(
                        f"Malformed OpenAI-compatible response payload: {exc}"
                    ) from exc

                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                return GenerationResult(
                    content=_clean_model_json_text(raw_content),
                    latency_ms=elapsed_ms,
                    response_format_used=mode_name,
                )
        finally:
            with self._lock:
                self._active_clients.discard(client)
            client.close()

        raise EndpointOfflineError("Failed to obtain structured JSON from local endpoint.")
