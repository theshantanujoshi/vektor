"""Versioned canonical prompts and repair prompts for the M3 coaching narrator."""

from __future__ import annotations

import json
from typing import Any

from vektor.narrator.models import (
    HypothesisVerifyOutput,
    HypothesisVerifyPayload,
    NarrationScope,
    RunDebriefOutput,
    RunDebriefPayload,
)

_RUN_DEBRIEF_INSTRUCTIONS = (
    "You are Vektor's post-run coaching narrator. Summarize the deterministic analysis strictly "
    "as JSON matching the requested schema. Rules: (1) Use ONLY segment_id, attribution_id, "
    "hypothesis_id, metric_key, and numbers from the input JSON; NEVER invent numbers, turns, "
    "or metrics. (2) Preserve uncertainty: never claim a 'proposed', 'testing', 'refuted', "
    "'not_executed', or 'inconclusive' hypothesis is confirmed or supported. (3) If rank > 1 "
    "attributions exist, populate alternative_caveat citing an alternative segment/factor. "
    "(4) Return JSON only without markdown fences."
)

_HYPOTHESIS_VERIFY_INSTRUCTIONS = (
    "You are Vektor's hypothesis verification narrator. Explain WHY the deterministic engine "
    "reached the recorded verdict strictly as JSON matching the requested schema. Rules: "
    "(1) State the exact verdict status (e.g. SUPPORTED, REFUTED, NOT_EXECUTED, INCONCLUSIVE, "
    "PROPOSED) and NEVER change or overstate it. (2) Use ONLY IDs, metrics, and numbers from "
    "the input JSON. (3) If exit_speed_preserved is false, state explicitly that exit speed was "
    "not preserved. (4) Return JSON only without markdown fences."
)


def _compact_payload_json(payload: RunDebriefPayload | HypothesisVerifyPayload) -> str:
    raw = payload.model_dump(mode="json")
    raw.pop("deterministic_summary_markdown", None)
    return json.dumps(raw, separators=(",", ":"), ensure_ascii=True)


def build_narration_messages(
    scope: NarrationScope,
    payload: RunDebriefPayload | HypothesisVerifyPayload,
) -> tuple[list[dict[str, str]], dict[str, Any]]:
    """Build compact prompt messages and target JSON schema for a narration scope."""
    if scope == "run_debrief":
        schema = RunDebriefOutput.model_json_schema()
        sys_msg = _RUN_DEBRIEF_INSTRUCTIONS
    else:
        schema = HypothesisVerifyOutput.model_json_schema()
        sys_msg = _HYPOTHESIS_VERIFY_INSTRUCTIONS

    compact_json = _compact_payload_json(payload)
    user_msg = (
        f"Output JSON conforming to keys {list(schema.get('properties', {}).keys())}.\n"
        f"Deterministic evidence:\n{compact_json}"
    )
    messages = [
        {"role": "system", "content": sys_msg},
        {"role": "user", "content": user_msg},
    ]
    return messages, schema


def build_repair_messages(
    scope: NarrationScope,
    payload: RunDebriefPayload | HypothesisVerifyPayload,
    *,
    invalid_raw: str,
    violations: list[str],
) -> list[dict[str, str]]:
    """Build bounded single-retry repair messages citing exact grounding violations."""
    base_messages, _ = build_narration_messages(scope, payload)
    violations_text = "\n".join(f"- {v}" for v in violations[:8])
    repair_prompt = (
        "Your previous JSON failed deterministic grounding validation for these exact reasons:\n"
        f"{violations_text}\n"
        "Regenerate the complete valid JSON object using ONLY exact IDs, status, and numbers "
        "present in the deterministic evidence."
    )
    return [
        *base_messages,
        {"role": "assistant", "content": invalid_raw[:1500]},
        {"role": "user", "content": repair_prompt},
    ]
