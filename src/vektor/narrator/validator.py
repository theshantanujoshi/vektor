"""Deterministic post-generation grounding validator and bounded repair loop."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable

from pydantic import ValidationError

from vektor.core.schema import AttributionFactor
from vektor.narrator.models import (
    GroundingReport,
    HypothesisVerifyOutput,
    HypothesisVerifyPayload,
    NarrationScope,
    RunDebriefOutput,
    RunDebriefPayload,
)

_LEAKAGE_MARKERS = (
    "CANONICAL_PAYLOAD",
    "SYSTEM:",
    "USER:",
    "<think>",
    "```",
)
_REMOTE_URL_RE = re.compile(r"https?://[^\s]+", re.IGNORECASE)
_ID_TOKEN_RE = re.compile(r"\b(?:seg|hyp|att|line)_[A-Za-z0-9_]+\b")
_METRIC_TOKEN_RE = re.compile(
    r"\b[a-z][a-z0-9_]*_(?:overlap_ms|ratio|rate|offset_m|speed_kmh|bias_pct|pct)\b"
)
_MEASURED_NUM_RE = re.compile(
    r"(?<![A-Za-z0-9_])([+-]?\d+(?:\.\d+)?)\s*"
    r"((?:ms|sec|seconds|s|km/h|kmh|m|reversals/s)\b|%)",
    re.IGNORECASE,
)
_RATIO_SLASH_RE = re.compile(r"(?<![A-Za-z0-9_./])(\d+)\s*/\s*(\d+)(?![A-Za-z0-9_./])")

_BENIGN_SUPPORT_LABEL_RE = re.compile(r"\bmost\s+supported\s+explanation\b", re.IGNORECASE)
_CONFIRMATION_RE = re.compile(
    r"\b(confirmed|supported|proven|verified\s+(?:gain|improvement|as\s+supported)|"
    r"experiment\s+succeeded)\b",
    re.IGNORECASE,
)
_NEGATION_PREFIX_RE = re.compile(
    r"\b(?:not|never|no|neither|nor|cannot|can't|without|awaiting)\b(?:\s+\w+){0,3}\s*$",
    re.IGNORECASE,
)


def _has_unnegated_confirmation_claim(text: str) -> bool:
    """Return True if text asserts confirmation/support without negation or Vektor's label."""
    scrubbed = _BENIGN_SUPPORT_LABEL_RE.sub("", text)
    for match in _CONFIRMATION_RE.finditer(scrubbed):
        prefix = scrubbed[max(0, match.start() - 48) : match.start()]
        if _NEGATION_PREFIX_RE.search(prefix):
            continue
        return True
    return False
_CERTAINTY_OVERCLAIM_RE = re.compile(
    r"\b(only\s+possible\s+cause|sole\s+cause|100%\s+certain|definitively\s+proven)\b",
    re.IGNORECASE,
)


def _extract_prose_fields(output: RunDebriefOutput | HypothesisVerifyOutput) -> list[str]:
    if isinstance(output, RunDebriefOutput):
        texts = [output.headline, output.causal_summary, output.confidence_note]
        if output.alternative_caveat:
            texts.append(output.alternative_caveat)
        for cue in output.priority_actions:
            texts.extend([cue.action, cue.target_summary])
        return texts
    texts = [
        output.headline,
        output.verdict_explanation,
        output.evidence_breakdown,
        output.next_step,
    ]
    if output.caveat:
        texts.append(output.caveat)
    return texts


def _collect_payload_entities_and_numbers(
    payload: RunDebriefPayload | HypothesisVerifyPayload,
) -> tuple[dict[str, set[str]], list[float], list[tuple[float, float]]]:
    segments: set[str] = set()
    attributions: set[str] = set()
    hypotheses: set[str] = set()
    lines: set[str] = set()
    metrics: set[str] = set()
    factors: set[str] = {f.value for f in AttributionFactor}
    scalars: list[float] = []
    intervals: list[tuple[float, float]] = []

    def _add_scalar(val: float | int | bool | None) -> None:
        if isinstance(val, bool) or val is None:
            return
        fval = float(val)
        if not math.isfinite(fval):
            return
        scalars.append(fval)
        scalars.append(abs(fval))
        scalars.append(fval / 1000.0)
        scalars.append(abs(fval) / 1000.0)
        if -1.0 <= fval <= 1.0:
            scalars.append(abs(fval) * 100.0)

    if isinstance(payload, RunDebriefPayload):
        _add_scalar(payload.player_total_time_ms)
        _add_scalar(payload.ref_median_time_ms)
        _add_scalar(payload.total_deficit_ms)
        if payload.matched_line_id:
            lines.add(payload.matched_line_id)
        for attr in payload.attributions:
            attributions.add(attr.attribution_id)
            segments.add(attr.segment_id)
            _add_scalar(attr.rank)
            _add_scalar(attr.deficit_ms_low)
            _add_scalar(attr.deficit_ms_median)
            _add_scalar(attr.deficit_ms_high)
            _add_scalar(attr.onset_s_m)
            _add_scalar(attr.onset_offset_before_segment_m)
            _add_scalar(attr.carryover_ms)
            _add_scalar(attr.intrinsic_ms)
            intervals.append((attr.deficit_ms_low, attr.deficit_ms_high))
            for mk, mv in attr.evidence_metrics.items():
                metrics.add(mk)
                _add_scalar(mv)
        for hyp in payload.hypotheses:
            hypotheses.add(hyp.hypothesis_id)
            segments.add(hyp.segment_id)
            attributions.add(hyp.attribution_id)
            _add_scalar(hyp.expected_gain_ms_low)
            _add_scalar(hyp.expected_gain_ms_high)
            intervals.append((hyp.expected_gain_ms_low, hyp.expected_gain_ms_high))
            for pred in hyp.target_predicates:
                metrics.add(pred.metric_key)
                _add_scalar(pred.target_low)
                _add_scalar(pred.target_high)
                _add_scalar(pred.baseline_value)
        for drill in payload.drills:
            segments.add(drill.segment_id)
            _add_scalar(drill.priority)
            _add_scalar(drill.estimated_gain_ms_low)
            _add_scalar(drill.estimated_gain_ms_high)
            intervals.append((drill.estimated_gain_ms_low, drill.estimated_gain_ms_high))
    else:
        hypotheses.add(payload.hypothesis_id)
        segments.add(payload.segment_id)
        attributions.add(payload.attribution_id)
        _add_scalar(payload.expected_gain_ms_low)
        _add_scalar(payload.expected_gain_ms_high)
        intervals.append((payload.expected_gain_ms_low, payload.expected_gain_ms_high))
        _add_scalar(len(payload.baseline_run_ids))
        _add_scalar(len(payload.followup_run_ids))
        for pred in payload.target_predicates:
            metrics.add(pred.metric_key)
            _add_scalar(pred.target_low)
            _add_scalar(pred.target_high)
            _add_scalar(pred.baseline_value)
        for k, v in payload.evaluation_summary.items():
            if k == "primary_metric_key" and isinstance(v, str):
                metrics.add(v)
            elif isinstance(v, (int, float)) and not isinstance(v, bool):
                _add_scalar(v)
        if payload.baseline_noise_95_ms is not None:
            scalars.append(95.0)

    entities = {
        "segments": segments,
        "attributions": attributions,
        "hypotheses": hypotheses,
        "lines": lines,
        "metrics": metrics,
        "factors": factors,
    }
    return entities, scalars, intervals


def _is_number_grounded(
    val: float,
    unit: str,
    scalars: list[float],
    intervals: list[tuple[float, float]],
) -> bool:
    u = unit.lower()
    tol = 0.2 if u in {"s", "sec", "seconds", "m", "reversals/s"} else 1.1
    candidates = [val, abs(val)]
    if u in {"s", "sec", "seconds"}:
        candidates.extend([val * 1000.0, abs(val) * 1000.0])

    for cand in candidates:
        for ref in scalars:
            rel_tol = max(tol, 0.015 * abs(ref))
            if abs(cand - ref) <= rel_tol:
                return True
        for lo, hi in intervals:
            if (lo - tol) <= cand <= (hi + tol):
                return True
    return False


def validate_grounded_output(
    scope: NarrationScope,
    raw_text: str,
    payload: RunDebriefPayload | HypothesisVerifyPayload,
) -> tuple[RunDebriefOutput | HypothesisVerifyOutput | None, GroundingReport]:
    """Deterministically validate LLM JSON output against canonical Vektor evidence."""
    violations: list[str] = []
    try:
        raw_obj = json.loads(raw_text)
    except (ValueError, TypeError) as exc:
        return None, GroundingReport(
            passed=False,
            violations=[f"JSON_PARSE_ERROR: {exc}"],
        )

    try:
        output: RunDebriefOutput | HypothesisVerifyOutput
        if scope == "run_debrief":
            output = RunDebriefOutput.model_validate(raw_obj)
        else:
            output = HypothesisVerifyOutput.model_validate(raw_obj)
    except ValidationError as exc:
        msgs = [f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}" for e in exc.errors()]
        return None, GroundingReport(
            passed=False,
            violations=[f"SCHEMA_ERROR: {'; '.join(msgs[:4])}"],
        )

    prose_fields = _extract_prose_fields(output)
    full_prose = "\n".join(prose_fields)

    # 1. Safety / leakage bounds.
    for marker in _LEAKAGE_MARKERS:
        if marker in full_prose:
            violations.append(f"SAFETY_VIOLATION: disallowed marker '{marker}' in output.")
    if _REMOTE_URL_RE.search(full_prose):
        violations.append("SAFETY_VIOLATION: unexpected external URL in coaching prose.")

    # 2. Closed-world entity validation.
    entities, scalars, intervals = _collect_payload_entities_and_numbers(payload)
    if isinstance(output, RunDebriefOutput):
        for cue in output.priority_actions:
            if cue.segment_id not in entities["segments"]:
                violations.append(
                    f"UNKNOWN_ENTITY: priority_actions segment_id '{cue.segment_id}' "
                    "not in payload."
                )
            if cue.hypothesis_id and cue.hypothesis_id not in entities["hypotheses"]:
                violations.append(
                    f"UNKNOWN_ENTITY: hypothesis_id '{cue.hypothesis_id}' not in payload."
                )
            if cue.attribution_id and cue.attribution_id not in entities["attributions"]:
                violations.append(
                    f"UNKNOWN_ENTITY: attribution_id '{cue.attribution_id}' not in payload."
                )

    for tok in _ID_TOKEN_RE.findall(full_prose):
        if tok.startswith("seg_") and tok not in entities["segments"]:
            violations.append(f"UNKNOWN_ENTITY: segment token '{tok}' not in payload.")
        elif tok.startswith("hyp_") and tok not in entities["hypotheses"]:
            violations.append(f"UNKNOWN_ENTITY: hypothesis token '{tok}' not in payload.")
        elif tok.startswith("att_") and tok not in entities["attributions"]:
            violations.append(f"UNKNOWN_ENTITY: attribution token '{tok}' not in payload.")
        elif (
            tok.startswith("line_")
            and tok not in entities["lines"]
            and tok not in entities["factors"]
        ):
            violations.append(f"UNKNOWN_ENTITY: line token '{tok}' not in payload.")

    for mtok in _METRIC_TOKEN_RE.findall(full_prose):
        if mtok not in entities["metrics"]:
            violations.append(f"UNKNOWN_ENTITY: metric '{mtok}' not present in payload.")

    # 3. Numeric & unit fidelity.
    for num_str, unit in _MEASURED_NUM_RE.findall(full_prose):
        num_val = float(num_str)
        if not _is_number_grounded(num_val, unit, scalars, intervals):
            violations.append(
                f"NUMERIC_UNGROUNDED: measured value '{num_str} {unit}' does not match payload."
            )
    for num_a, num_b in _RATIO_SLASH_RE.findall(full_prose):
        if not (
            _is_number_grounded(float(num_a), "", scalars, intervals)
            and _is_number_grounded(float(num_b), "", scalars, intervals)
        ):
            violations.append(
                f"NUMERIC_UNGROUNDED: count '{num_a}/{num_b}' does not match payload counts."
            )

    # 4. Epistemic & verdict discipline + alternative preservation.
    if isinstance(payload, HypothesisVerifyPayload):
        assert isinstance(output, HypothesisVerifyOutput)
        expected_status = payload.status.upper()
        header_and_verdict = f"{output.headline}\n{output.verdict_explanation}".upper()
        if expected_status not in header_and_verdict:
            violations.append(
                f"EPISTEMIC_VIOLATION: output must explicitly state verdict '{expected_status}'."
            )
        if payload.status != "supported" and _has_unnegated_confirmation_claim(full_prose):
            violations.append(
                f"EPISTEMIC_VIOLATION: cannot claim confirmation/supported when status is "
                f"'{payload.status}'."
            )
        if payload.exit_speed_preserved is False and re.search(
            r"\bexit\s+speed\s+(?:was\s+)?preserved\b", full_prose, re.IGNORECASE
        ):
            violations.append(
                "EPISTEMIC_VIOLATION: claimed exit speed preserved when exit_speed_preserved=False."
            )
    else:
        assert isinstance(output, RunDebriefOutput)
        all_unverified = all(h.status != "supported" for h in payload.hypotheses)
        if (
            payload.hypotheses
            and all_unverified
            and _has_unnegated_confirmation_claim(full_prose)
        ):
            violations.append(
                "EPISTEMIC_VIOLATION: cannot claim hypotheses are confirmed/supported "
                "before verification."
            )
        if _CERTAINTY_OVERCLAIM_RE.search(full_prose):
            violations.append(
                "EPISTEMIC_VIOLATION: absolute causal certainty language is disallowed."
            )
        alt_attrs = [a for a in payload.attributions if a.rank > 1]
        if alt_attrs:
            caveat = (output.alternative_caveat or "").strip()
            has_alt_mention = bool(caveat) and any(
                (
                    a.segment_id in caveat
                    or a.primary_factor in caveat
                    or "alternative" in caveat.lower()
                )
                for a in alt_attrs
            )
            if not has_alt_mention:
                violations.append(
                    "ALTERNATIVE_ERASED: rank > 1 alternative attributions exist; "
                    "alternative_caveat must reference an alternative segment or factor."
                )

    if violations:
        return None, GroundingReport(passed=False, violations=violations)
    return output, GroundingReport(passed=True, violations=[])


def run_grounded_generation(
    *,
    scope: NarrationScope,
    payload: RunDebriefPayload | HypothesisVerifyPayload,
    generate_fn: Callable[[list[dict[str, str]]], tuple[str, float]],
    initial_messages: list[dict[str, str]],
    repair_messages_fn: Callable[[str, list[str]], list[dict[str, str]]],
) -> tuple[
    RunDebriefOutput | HypothesisVerifyOutput | None,
    GroundingReport,
    float,
    int,
]:
    """Execute initial LLM call plus at most 1 bounded repair retry on grounding failure."""
    raw_1, lat_1 = generate_fn(initial_messages)
    parsed_1, report_1 = validate_grounded_output(scope, raw_1, payload)
    if report_1.passed and parsed_1 is not None:
        return parsed_1, report_1, lat_1, 1

    repair_msgs = repair_messages_fn(raw_1, report_1.violations)
    raw_2, lat_2 = generate_fn(repair_msgs)
    parsed_2, report_2 = validate_grounded_output(scope, raw_2, payload)
    total_lat = lat_1 + lat_2
    if report_2.passed and parsed_2 is not None:
        return (
            parsed_2,
            GroundingReport(passed=True, violations=[], repair_attempted=True),
            total_lat,
            2,
        )

    reason = "; ".join(report_2.violations[:3]) or "Grounding validation failed"
    return (
        None,
        GroundingReport(
            passed=False,
            violations=report_2.violations,
            repair_attempted=True,
            fallback_used=True,
            fallback_reason=reason,
        ),
        total_lat,
        2,
    )
