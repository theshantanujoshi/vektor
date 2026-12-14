"""Receipt-based checks for assistant prose and structured presentation blocks."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from typing import Any

_NUMBER = re.compile(r"(?<![\w.-])[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?(?![\w])")
_ID = re.compile(
    r"\b(?:run|seg|hyp|att|insight|anomaly|model)[_-][\w-]+\b|"
    r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b",
    re.I,
)
_UNSAFE = re.compile(
    r"https?://|www\.|<[^>]+>|javascript:|data:|SYSTEM:|CANONICAL_PAYLOAD|"
    r"system prompt|developer message|```|\[.*?\]\s*\(",
    re.I,
)
_CAUSE = re.compile(
    r"\b(?:causes?|caused|proves?|guarantees?|definitely because|leads? to|results? in|"
    r"establishes? causation|confirmed|verified gain)\b",
    re.I,
)


def _plain(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


@dataclass(frozen=True)
class ValidationOutcome:
    valid: bool
    errors: tuple[str, ...] = ()

    @property
    def accepted(self) -> bool:
        return self.valid


class AssistantResponseValidator:
    """The model supplies prose only; even presentation blocks must match receipts."""

    def validate(
        self,
        draft: str | dict,
        receipts: Any,
        *,
        user_prompt: str = "",
        supported_hypotheses: Any = (),
        charts: Any = (),
        citations: Any = (),
    ) -> ValidationOutcome:
        sources = _plain(receipts)
        hypotheses = _plain(supported_hypotheses)
        source_text = json.dumps(sources, ensure_ascii=False, default=str) + " " + user_prompt
        body = _plain(draft)
        if isinstance(body, dict):
            charts = body.get("charts", charts)
            citations = body.get("citations", citations)
            prose = str(body.get("content", ""))
        else:
            prose = str(body)
        errors = []
        texts = [prose, json.dumps(_plain(charts)), json.dumps(_plain(citations))]
        if any(_UNSAFE.search(t) for t in texts):
            errors.append("Unsafe markup, external link, or prompt leakage")

        def normalize(t):
            return re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", t)

        allowed = [float(n.group()) for n in _NUMBER.finditer(normalize(source_text))]
        for token in _NUMBER.finditer(normalize(" ".join(texts))):
            number = float(token.group())
            if not math.isfinite(number) or not any(
                math.isclose(number, v, rel_tol=0.00001, abs_tol=0.005) for v in allowed
            ):
                errors.append(f"Ungrounded number: {token.group()}")
        allowed_ids = set(_ID.findall(source_text))
        for token in _ID.findall(" ".join(texts)):
            if token not in allowed_ids:
                errors.append(f"Ungrounded identifier: {token}")

        def strings(value):
            if isinstance(value, dict):
                return set().union(*(strings(v) for v in value.values()))
            if isinstance(value, (tuple, list)):
                return set().union(*(strings(v) for v in value))
            return {value} if isinstance(value, str) else set()

        source_strings = strings(sources)
        for citation in _plain(citations):
            if not citation.get("id") or citation["id"] not in source_strings:
                errors.append("Ungrounded citation")
        # A supported hypothesis only licenses a scoped claim explicitly citing it.
        for sentence in re.split(r"[.!?\n]", " ".join(texts)):
            if _CAUSE.search(sentence) and not any(
                str(h.get("status", "")).upper() == "SUPPORTED"
                and h.get("hypothesis_id")
                and h["hypothesis_id"] in sentence
                and h["hypothesis_id"] in source_text
                for h in hypotheses
            ):
                errors.append("Causal claim requires a cited active SUPPORTED hypothesis")
        return ValidationOutcome(not errors, tuple(dict.fromkeys(errors)))
