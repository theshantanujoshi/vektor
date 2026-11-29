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


def _compact_payload_for_prompt(
    payload: RunDebriefPayload | HypothesisVerifyPayload,
    *,
    max_attributions: int = 8,
) -> str:
    """Serialize compact evidence keeping all IDs, metrics, and bounds within token budget."""
    if isinstance(payload, HypothesisVerifyPayload):
        raw = payload.model_dump(mode="json")
        return json.dumps(raw, separators=(",", ":"), ensure_ascii=True)

    compact_attrs = [
        {
            "attribution_id": a.attribution_id,
            "segment_id": a.segment_id,
            "rank": a.rank,
            "support_label": a.support_label,
            "primary_factor": a.primary_factor,
            "alternative_factors": a.alternative_factors,
            "deficit_ms_low": a.deficit_ms_low,
            "deficit_ms_median": a.deficit_ms_median,
            "deficit_ms_high": a.deficit_ms_high,
            "onset_s_m": a.onset_s_m,
            "carryover_ms": a.carryover_ms,
            "intrinsic_ms": a.intrinsic_ms,
        }
        for a in payload.attributions[:max_attributions]
    ]
    compact_hyps = [
        {
            "hypothesis_id": h.hypothesis_id,
            "segment_id": h.segment_id,
            "attribution_id": h.attribution_id,
            "status": h.status,
            "expected_gain_ms_low": h.expected_gain_ms_low,
            "expected_gain_ms_high": h.expected_gain_ms_high,
            "target_predicates": [p.model_dump(mode="json") for p in h.target_predicates],
            "recommended_drill": h.recommended_drill,
        }
        for h in payload.hypotheses
    ]
    compact_doc: dict[str, Any] = {
        "schema_version": payload.schema_version,
        "run_id": payload.run_id,
        "comparability_key": payload.comparability_key,
        "map_or_seed": payload.map_or_seed,
        "map_name": payload.map_name,
        "ruleset": payload.ruleset,
        "matched_line_id": payload.matched_line_id,
        "player_total_time_ms": payload.player_total_time_ms,
        "ref_median_time_ms": payload.ref_median_time_ms,
        "total_deficit_ms": payload.total_deficit_ms,
        "attributions": compact_attrs,
        "hypotheses": compact_hyps,
    }
    return json.dumps(compact_doc, separators=(",", ":"), ensure_ascii=True)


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

    compact_json = _compact_payload_for_prompt(payload)
    if len(compact_json) > 5500 and isinstance(payload, RunDebriefPayload):
        compact_json = _compact_payload_for_prompt(payload, max_attributions=4)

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
    violations_text = "\n".join(f"- {v}" for v in violations[:5])
    repair_prompt = (
        "Your previous JSON failed deterministic grounding validation for these exact reasons:\n"
        f"{violations_text}\n"
        "Regenerate the complete valid JSON object using ONLY exact IDs, status, and numbers "
        "present in the deterministic evidence."
    )
    return [
        *base_messages,
        {"role": "assistant", "content": invalid_raw[:600]},
        {"role": "user", "content": repair_prompt},
    ]
