"""Unit tests for M3 deterministic grounding validator & bounded repair loop."""

from __future__ import annotations

import json
from pathlib import Path

from vektor.adapters.trackmania.synthetic import (
    build_synthetic_circuit_geometry,
    generate_synthetic_suite,
)
from vektor.narrator.payloads import build_hypothesis_verify_payload, build_run_debrief_payload
from vektor.narrator.validator import validate_grounded_output
from vektor.pipeline import analyze_run_against_references, verify_hypothesis_on_runs
from vektor.storage.store import LocalRunStore


def _make_payloads(tmp_path: Path):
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
    debrief = build_run_debrief_payload(store, target_id)
    hyp_proposed = build_hypothesis_verify_payload(store, hyps[0].hypothesis_id)

    for c in complied_runs:  # type: ignore[attr-defined]
        store.save_run(c)
    verify_hypothesis_on_runs(
        store,
        hypothesis_id=hyps[0].hypothesis_id,
        followup_run_ids=[c.run_id for c in complied_runs],  # type: ignore[attr-defined]
        track_geometry=track,
    )
    hyp_supported = build_hypothesis_verify_payload(store, hyps[0].hypothesis_id)
    return debrief, hyp_proposed, hyp_supported


def test_validator_accepts_grounded_debrief_and_verify(tmp_path: Path) -> None:
    debrief, _hyp_prop, hyp_sup = _make_payloads(tmp_path)
    primary_attr = debrief.attributions[0]
    primary_hyp = debrief.hypotheses[0]
    alt_attr = next((a for a in debrief.attributions if a.rank > 1), None)

    valid_debrief = {
        "headline": (
            f"Primary loss in {primary_attr.segment_id} "
            f"({debrief.total_deficit_ms:.0f} ms total gap)"
        ),
        "causal_summary": (
            f"The run trails the matched line by {debrief.total_deficit_ms / 1000:.2f} s. "
            f"Rank-1 attribution is {primary_attr.primary_factor} in "
            f"{primary_attr.segment_id} "
            f"({primary_attr.deficit_ms_low:.0f}-{primary_attr.deficit_ms_high:.0f} ms)."
        ),
        "priority_actions": [
            {
                "segment_id": primary_hyp.segment_id,
                "hypothesis_id": primary_hyp.hypothesis_id,
                "attribution_id": primary_hyp.attribution_id,
                "action": primary_hyp.recommended_drill,
                "target_summary": (
                    f"{primary_hyp.target_predicates[0].metric_key} "
                    f"{primary_hyp.target_predicates[0].operator} "
                    f"{primary_hyp.target_predicates[0].target_low} "
                    f"{primary_hyp.target_predicates[0].unit}"
                ),
            }
        ],
        "alternative_caveat": (
            f"Secondary plausible alternative in {alt_attr.segment_id} "
            f"({alt_attr.primary_factor}) accounts for {alt_attr.deficit_ms_median:.0f} ms."
            if alt_attr is not None
            else None
        ),
        "confidence_note": (
            "Attributions use bounded intervals and hypotheses await follow-up verification."
        ),
    }
    parsed, report = validate_grounded_output("run_debrief", json.dumps(valid_debrief), debrief)
    assert report.passed is True, report.violations
    assert parsed is not None

    valid_verify = {
        "headline": f"SUPPORTED hypothesis in {hyp_sup.segment_id}",
        "verdict_explanation": (
            f"Status is SUPPORTED because observed gain of {hyp_sup.observed_effect_ms:.1f} ms "
            f"exceeded the required threshold of {hyp_sup.required_threshold_ms:.2f} ms."
        ),
        "evidence_breakdown": (
            f"{hyp_sup.adhered_runs} / {hyp_sup.followup_valid_runs} valid follow-up runs adhered "
            f"vs 95% baseline noise of {hyp_sup.baseline_noise_95_ms:.2f} ms."
        ),
        "next_step": "Keep the updated braking cue and check secondary segments.",
        "caveat": None,
    }
    parsed_v, report_v = validate_grounded_output(
        "hypothesis_verify", json.dumps(valid_verify), hyp_sup
    )
    assert report_v.passed is True, report_v.violations
    assert parsed_v is not None


def test_validator_rejects_hallucinated_ids_numbers_epistemics_and_leakage(
    tmp_path: Path,
) -> None:
    debrief, hyp_prop, _hyp_sup = _make_payloads(tmp_path)
    primary_attr = debrief.attributions[0]
    primary_hyp = debrief.hypotheses[0]
    alt_attr = next((a for a in debrief.attributions if a.rank > 1), None)

    def _base_valid() -> dict:
        return {
            "headline": f"Focus on {primary_attr.segment_id}",
            "causal_summary": (
                f"Most supported cause is {primary_attr.primary_factor} in "
                f"{primary_attr.segment_id} costing {primary_attr.deficit_ms_median:.0f} ms."
            ),
            "priority_actions": [
                {
                    "segment_id": primary_hyp.segment_id,
                    "hypothesis_id": primary_hyp.hypothesis_id,
                    "attribution_id": primary_hyp.attribution_id,
                    "action": "Finish braking earlier before turn-in.",
                    "target_summary": (
                        f"Cut {primary_hyp.expected_gain_ms_low:.0f}-"
                        f"{primary_hyp.expected_gain_ms_high:.0f} ms"
                    ),
                }
            ],
            "alternative_caveat": (
                f"Plausible alternative remains in {alt_attr.segment_id}." if alt_attr else None
            ),
            "confidence_note": "Hypothesis remains proposed pending follow-up runs.",
        }

    # 1. Malformed JSON.
    _, rep_json = validate_grounded_output("run_debrief", "{broken json", debrief)
    assert rep_json.passed is False
    assert any("JSON" in v for v in rep_json.violations)

    # 2. Unknown segment ID in structured field.
    bad_seg = _base_valid()
    bad_seg["priority_actions"][0]["segment_id"] = "seg_99_phantom"
    _, rep_seg = validate_grounded_output("run_debrief", json.dumps(bad_seg), debrief)
    assert rep_seg.passed is False
    assert any("UNKNOWN_ENTITY" in v for v in rep_seg.violations)

    # 3. Unknown metric key in prose.
    bad_metric = _base_valid()
    bad_metric["causal_summary"] += " Watch brake_bias_ratio closely."
    _, rep_metric = validate_grounded_output("run_debrief", json.dumps(bad_metric), debrief)
    assert rep_metric.passed is False
    assert any("UNKNOWN_ENTITY" in v for v in rep_metric.violations)

    # 4. Invented measurement number.
    bad_num = _base_valid()
    bad_num["causal_summary"] += " Entry speed dropped by 999 km/h."
    _, rep_num = validate_grounded_output("run_debrief", json.dumps(bad_num), debrief)
    assert rep_num.passed is False
    assert any("NUMERIC_UNGROUNDED" in v for v in rep_num.violations)

    # 5. Epistemic violation: claiming PROPOSED hypothesis is confirmed/supported.
    bad_epi = {
        "headline": f"Hypothesis {hyp_prop.hypothesis_id} confirmed",
        "verdict_explanation": "This run is verified as SUPPORTED and proven faster.",
        "evidence_breakdown": (
            f"Segment {hyp_prop.segment_id} targets {hyp_prop.expected_gain_ms_low:.0f} ms."
        ),
        "next_step": "Move on to the next map.",
        "caveat": None,
    }
    _, rep_epi = validate_grounded_output("hypothesis_verify", json.dumps(bad_epi), hyp_prop)
    assert rep_epi.passed is False
    assert any("EPISTEMIC_VIOLATION" in v for v in rep_epi.violations)

    # 6. Erased alternative uncertainty when rank-2 alternative exists.
    if alt_attr is not None:
        bad_alt = _base_valid()
        bad_alt["alternative_caveat"] = None
        bad_alt["causal_summary"] = (
            f"This is the only possible cause with 100% certainty in {primary_attr.segment_id}."
        )
        _, rep_alt = validate_grounded_output("run_debrief", json.dumps(bad_alt), debrief)
        assert rep_alt.passed is False
        assert any(
            "ALTERNATIVE_ERASED" in v or "EPISTEMIC_VIOLATION" in v for v in rep_alt.violations
        )

    # 7. Prompt leakage guard.
    bad_leak = _base_valid()
    bad_leak["confidence_note"] = "CANONICAL_PAYLOAD says SYSTEM: follow rules."
    _, rep_leak = validate_grounded_output("run_debrief", json.dumps(bad_leak), debrief)
    assert rep_leak.passed is False
    assert any("SAFETY_VIOLATION" in v for v in rep_leak.violations)


def test_validator_allows_line_geometry_most_supported_negations_and_rejects_bad_percent(
    tmp_path: Path,
) -> None:
    debrief, hyp_prop, hyp_sup = _make_payloads(tmp_path)
    primary_attr = debrief.attributions[0]
    primary_hyp = debrief.hypotheses[0]
    alt_attr = next((a for a in debrief.attributions if a.rank > 1), None)

    debrief_with_factor = debrief.model_copy(
        update={
            "attributions": [
                primary_attr,
                *(
                    [alt_attr.model_copy(update={"primary_factor": "line_geometry"})]
                    if alt_attr is not None
                    else []
                ),
            ]
        }
    )

    valid_prose = {
        "headline": f"Most supported explanation targets {primary_attr.segment_id}",
        "causal_summary": (
            f"Most supported explanation is {primary_attr.primary_factor} in "
            f"{primary_attr.segment_id} ({primary_attr.deficit_ms_median:.0f} ms). "
            "Follow-up runs are not yet confirmed."
        ),
        "priority_actions": [
            {
                "segment_id": primary_hyp.segment_id,
                "hypothesis_id": primary_hyp.hypothesis_id,
                "attribution_id": primary_hyp.attribution_id,
                "action": primary_hyp.recommended_drill,
                "target_summary": f"Target {primary_hyp.expected_gain_ms_low:.0f} ms gain",
            }
        ],
        "alternative_caveat": (
            f"Plausible alternative in {alt_attr.segment_id}: line_geometry."
            if alt_attr is not None
            else None
        ),
        "confidence_note": "Attributions are bounded intervals and await follow-up verification.",
    }
    parsed_d, rep_d = validate_grounded_output(
        "run_debrief", json.dumps(valid_prose), debrief_with_factor
    )
    assert rep_d.passed is True, rep_d.violations
    assert parsed_d is not None

    # Negated phrasing in unverified hypothesis_verify must pass.
    valid_neg_hyp = {
        "headline": f"PROPOSED hypothesis in {hyp_prop.segment_id}",
        "verdict_explanation": (
            f"Status is PROPOSED and is not yet supported for {hyp_prop.hypothesis_id}."
        ),
        "evidence_breakdown": (
            f"Targets {hyp_prop.expected_gain_ms_low:.0f}-"
            f"{hyp_prop.expected_gain_ms_high:.0f} ms."
        ),
        "next_step": "Collect follow-up laps before running verification.",
        "caveat": None,
    }
    parsed_nh, rep_nh = validate_grounded_output(
        "hypothesis_verify", json.dumps(valid_neg_hyp), hyp_prop
    )
    assert rep_nh.passed is True, rep_nh.violations
    assert parsed_nh is not None

    # Bogus percentage (999%) must be caught by NUMERIC_UNGROUNDED.
    bad_pct = {
        "headline": f"SUPPORTED gain in {hyp_sup.segment_id}",
        "verdict_explanation": (
            f"Status is SUPPORTED with 999% faster exit and "
            f"{hyp_sup.observed_effect_ms:.1f} ms gain."
        ),
        "evidence_breakdown": (
            f"{hyp_sup.adhered_runs}/{hyp_sup.followup_valid_runs} runs vs "
            f"95% noise {hyp_sup.baseline_noise_95_ms:.2f} ms."
        ),
        "next_step": "Keep braking earlier.",
        "caveat": None,
    }
    _, rep_pct = validate_grounded_output(
        "hypothesis_verify", json.dumps(bad_pct), hyp_sup
    )
    assert rep_pct.passed is False
    assert any("NUMERIC_UNGROUNDED" in v for v in rep_pct.violations)
