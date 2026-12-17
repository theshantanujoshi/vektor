"""Canonical deterministic payload builders, content hashing, and Markdown renderers."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from vektor.alignment.spatial import align_run_to_track
from vektor.coaching.composer import compose_coaching_report
from vektor.core.schema import CanonicalRun, CoachingHypothesis, PerformanceAttribution
from vektor.narrator.models import (
    AttributionEvidencePayload,
    DrillPayload,
    HypothesisSummaryPayload,
    HypothesisVerifyOutput,
    HypothesisVerifyPayload,
    NarrationScope,
    PredicatePayload,
    RunDebriefOutput,
    RunDebriefPayload,
)
from vektor.practice.tombstones import (
    lifecycle_operation_lock,
    list_excluded_run_ids,
    list_pending_delete_run_ids,
)
from vektor.storage.store import LocalRunStore


class RunNotAnalyzedError(ValueError):
    """Raised when requesting run narration before deterministic attribution exists."""


def _to_predicate_payloads(hyp: CoachingHypothesis) -> list[PredicatePayload]:
    return [
        PredicatePayload(
            metric_key=p.metric_key,
            operator=p.operator,
            target_low=round(float(p.target_low), 4),
            target_high=round(float(p.target_high), 4) if p.target_high is not None else None,
            baseline_value=round(float(p.baseline_value), 4),
            unit=p.unit,
        )
        for p in hyp.target_predicates
    ]


def _resolve_refs_and_report(
    store: LocalRunStore,
    player_run: CanonicalRun,
    attributions: list[PerformanceAttribution],
    hypotheses: list[CoachingHypothesis],
) -> tuple[list[CanonicalRun], str | None, Any]:
    with lifecycle_operation_lock(store.base_dir):
        return _resolve_refs_and_report_locked(store, player_run, attributions, hypotheses)


def _resolve_refs_and_report_locked(
    store: LocalRunStore,
    player_run: CanonicalRun,
    attributions: list[PerformanceAttribution],
    hypotheses: list[CoachingHypothesis],
) -> tuple[list[CanonicalRun], str | None, Any]:
    comp_key = player_run.context.comparability_key()
    unavailable = list_excluded_run_ids(store.base_dir) | list_pending_delete_run_ids(
        store.base_dir
    )
    eligible = {
        run.run_id: run
        for run in store.list_runs(comparability_key=comp_key, is_reference=True)
        if run.run_id not in unavailable and run.outcome.valid_run and run.outcome.completed
    }
    ref_ids = list(dict.fromkeys(rid for attr in attributions for rid in attr.reference_run_ids))
    if not set(ref_ids) <= eligible.keys():
        raise RunNotAnalyzedError(
            f"Run '{player_run.run_id}' cites ineligible reference runs; analyze it again."
        )
    ref_runs = [eligible[rid] for rid in ref_ids] if ref_ids else list(eligible.values())
    if not ref_runs:
        raise RunNotAnalyzedError(
            f"Run '{player_run.run_id}' has no comparable reference runs in store."
        )

    matched_line_id: str | None = None
    track = None
    player_aligned = None

    snap_candidates = [f"snap_{player_run.run_id}_{comp_key}"]
    snap_candidates.extend(
        h.track_snapshot_id for h in hypotheses if h.track_snapshot_id is not None
    )
    for snap_id in snap_candidates:
        try:
            track, _segments = store.load_track_snapshot(
                snap_id, eligible_reference_run_ids=set(eligible)
            )
            player_aligned = align_run_to_track(player_run, track)
            matched_line_id = player_aligned.matched_line_id
            break
        except KeyError:
            continue

    report = compose_coaching_report(
        player_run=player_run,
        ref_runs=ref_runs,
        attributions=attributions,
        hypotheses=hypotheses,
        track=track,
        player_aligned=player_aligned,
    )
    resolved_line = matched_line_id or (
        f"{len(report.reference_run_ids)}_matched_refs" if report.reference_run_ids else None
    )
    return ref_runs, resolved_line, report


def build_run_debrief_payload(store: LocalRunStore, run_id: str) -> RunDebriefPayload:
    """Build compact scalar-only canonical input payload from frozen M1 store."""
    player_run = store.load_run(run_id)
    attributions = store.list_attributions(run_id)
    if not attributions:
        raise RunNotAnalyzedError(
            f"Run '{run_id}' has no persisted attributions; analyze it before narrating."
        )

    ordered_attrs = sorted(
        attributions,
        key=lambda a: (a.rank, -a.deficit_ms_median, a.segment_id),
    )
    comp_key = player_run.context.comparability_key()
    hypotheses = [
        h
        for h in store.list_hypotheses(comparability_key=comp_key)
        if h.hypothesis_id.startswith(f"hyp_{run_id}_") or run_id in h.baseline_run_ids
    ]
    attr_order = {a.segment_id: idx for idx, a in enumerate(ordered_attrs)}
    hypotheses.sort(key=lambda h: (attr_order.get(h.segment_id, 9999), h.hypothesis_id))

    ref_runs, matched_line_id, report = _resolve_refs_and_report(
        store, player_run, ordered_attrs, hypotheses
    )

    ref_median_time = float(player_run.outcome.total_time_ms - report.total_deficit_ms)
    has_public = bool(player_run.context.public_policy) or any(
        r.context.public_policy is not None for r in ref_runs
    )

    attr_payloads = [
        AttributionEvidencePayload(
            attribution_id=a.attribution_id,
            segment_id=a.segment_id,
            rank=a.rank,
            support_label=a.support_label,
            primary_factor=a.primary_factor.value,
            alternative_factors=[f.value for f in a.alternative_factors],
            deficit_ms_low=round(float(a.deficit_ms_low), 2),
            deficit_ms_median=round(float(a.deficit_ms_median), 2),
            deficit_ms_high=round(float(a.deficit_ms_high), 2),
            onset_s_m=round(float(a.onset_s_m), 2),
            onset_offset_before_segment_m=round(float(a.onset_offset_before_segment_m), 2),
            carryover_ms=(
                round(float(a.evidence_metrics["carryover_ms"]), 2)
                if "carryover_ms" in a.evidence_metrics
                else None
            ),
            intrinsic_ms=(
                round(float(a.evidence_metrics["intrinsic_ms"]), 2)
                if "intrinsic_ms" in a.evidence_metrics
                else None
            ),
            evidence_metrics={
                k: round(float(v), 4) for k, v in sorted(a.evidence_metrics.items())
            },
            explanation_summary=a.explanation_summary,
        )
        for a in ordered_attrs
    ]

    hyp_payloads = [
        HypothesisSummaryPayload(
            hypothesis_id=h.hypothesis_id,
            segment_id=h.segment_id,
            attribution_id=h.attribution_id,
            status=h.status.value,
            expected_gain_ms_low=round(float(h.expected_gain_ms_low), 1),
            expected_gain_ms_high=round(float(h.expected_gain_ms_high), 1),
            target_predicates=_to_predicate_payloads(h),
            recommended_drill=h.recommended_drill,
            statement=h.statement,
        )
        for h in hypotheses
    ]

    drill_payloads = [
        DrillPayload(
            priority=d.priority,
            segment_id=d.segment_id,
            focus_factor=d.focus_factor,
            estimated_gain_ms_low=round(float(d.estimated_gain_ms_range[0]), 1),
            estimated_gain_ms_high=round(float(d.estimated_gain_ms_range[1]), 1),
            instruction=d.instruction,
        )
        for d in report.training_plan
    ]

    return RunDebriefPayload(
        run_id=player_run.run_id,
        comparability_key=comp_key,
        game=player_run.context.game,
        map_or_seed=player_run.context.map_or_seed,
        map_name=player_run.context.map_name,
        ruleset=player_run.context.ruleset,
        matched_line_id=matched_line_id,
        player_total_time_ms=round(float(player_run.outcome.total_time_ms), 2),
        ref_median_time_ms=round(ref_median_time, 2),
        total_deficit_ms=round(float(report.total_deficit_ms), 2),
        has_public_reference=has_public,
        attributions=attr_payloads,
        hypotheses=hyp_payloads,
        drills=drill_payloads,
        deterministic_summary_markdown=report.summary_markdown,
    )


def build_hypothesis_verify_payload(
    store: LocalRunStore, hypothesis_id: str
) -> HypothesisVerifyPayload:
    """Build compact canonical input payload for hypothesis verification explanation."""
    hyp = store.load_hypothesis(hypothesis_id)
    ev: dict[str, float | int | str | bool] = dict(hyp.evaluation_summary)
    if "exit_speed_preserved" in ev:
        ev["exit_speed_preserved"] = bool(ev["exit_speed_preserved"])

    def _opt_int(key: str) -> int | None:
        val = ev.get(key)
        return int(val) if isinstance(val, (int, float)) and not isinstance(val, bool) else None

    def _opt_float(key: str) -> float | None:
        val = ev.get(key)
        return float(val) if isinstance(val, (int, float)) and not isinstance(val, bool) else None

    exit_preserved: bool | None = (
        bool(ev["exit_speed_preserved"]) if "exit_speed_preserved" in ev else None
    )

    return HypothesisVerifyPayload(
        hypothesis_id=hyp.hypothesis_id,
        comparability_key=hyp.comparability_key,
        segment_id=hyp.segment_id,
        attribution_id=hyp.attribution_id,
        status=hyp.status.value,
        statement=hyp.statement,
        recommended_drill=hyp.recommended_drill,
        expected_gain_ms_low=round(float(hyp.expected_gain_ms_low), 1),
        expected_gain_ms_high=round(float(hyp.expected_gain_ms_high), 1),
        target_predicates=_to_predicate_payloads(hyp),
        baseline_run_ids=list(hyp.baseline_run_ids),
        followup_run_ids=list(hyp.followup_run_ids),
        evaluation_summary=ev,
        baseline_runs=_opt_int("baseline_runs"),
        followup_valid_runs=_opt_int("followup_valid_runs"),
        followup_invalid_runs=_opt_int("followup_invalid_runs"),
        adhered_runs=_opt_int("adhered_runs"),
        non_adhered_runs=_opt_int("non_adhered_runs"),
        baseline_median_ms=_opt_float("baseline_median_ms"),
        observed_effect_ms=_opt_float("observed_effect_ms"),
        baseline_noise_95_ms=_opt_float("baseline_noise_95_ms"),
        minimum_practical_effect_ms=_opt_float("minimum_practical_effect_ms"),
        required_threshold_ms=_opt_float("required_threshold_ms"),
        noise_source=str(ev["noise_source"]) if "noise_source" in ev else None,
        exit_speed_preserved=exit_preserved,
        adhered_exit_speed_kmh=_opt_float("adhered_exit_speed_kmh"),
        baseline_exit_speed_kmh=_opt_float("baseline_exit_speed_kmh"),
    )


def compute_input_hash(
    *,
    scope: NarrationScope,
    target_id: str,
    payload: RunDebriefPayload | HypothesisVerifyPayload,
    prompt_version: str,
    validator_version: str,
    model_id: str,
) -> str:
    """Compute SHA-256 content-addressed cache digest across all narration inputs."""
    envelope: dict[str, Any] = {
        "scope": scope,
        "target_id": target_id,
        "payload": payload.model_dump(mode="json"),
        "prompt_version": prompt_version,
        "validator_version": validator_version,
        "model_id": model_id,
    }
    raw = json.dumps(envelope, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def render_deterministic_fallback(
    scope: NarrationScope,
    payload: RunDebriefPayload | HypothesisVerifyPayload,
    *,
    reason: str | None = None,
) -> str:
    """Render guaranteed-accurate deterministic Markdown when LLM output is unused."""
    if scope == "run_debrief":
        assert isinstance(payload, RunDebriefPayload)
        prefix = f"> Deterministic fallback ({reason})\n\n" if reason else ""
        return f"{prefix}{payload.deterministic_summary_markdown}"

    assert isinstance(payload, HypothesisVerifyPayload)
    lines = [
        f"### Hypothesis {payload.hypothesis_id} — `{payload.status.upper()}`",
        "",
        payload.statement,
        f"- **Drill:** {payload.recommended_drill}",
        (
            f"- **Expected Gain:** {payload.expected_gain_ms_low:.0f}–"
            f"{payload.expected_gain_ms_high:.0f} ms"
        ),
    ]
    if payload.observed_effect_ms is not None and payload.required_threshold_ms is not None:
        lines.extend(
            [
                (
                    f"- **Adherence:** {payload.adhered_runs or 0} / "
                    f"{payload.followup_valid_runs or 0} valid follow-up runs"
                ),
                (
                    f"- **Observed Effect vs Threshold:** {payload.observed_effect_ms:.2f} ms vs "
                    f"{payload.required_threshold_ms:.2f} ms "
                    f"(95% noise={payload.baseline_noise_95_ms or 0.0:.2f} ms, "
                    f"min practical={payload.minimum_practical_effect_ms or 0.0:.2f} ms)"
                ),
                f"- **Exit Speed Preserved:** {'Yes' if payload.exit_speed_preserved else 'No'}",
            ]
        )
    else:
        lines.append("- **Verification:** No follow-up evaluation run submitted yet.")
    if reason:
        lines.insert(0, f"> Deterministic fallback ({reason})\n")
    return "\n".join(lines)


def render_narration_markdown(
    scope: NarrationScope,
    output: RunDebriefOutput | HypothesisVerifyOutput,
    payload: RunDebriefPayload | HypothesisVerifyPayload,
) -> str:
    """Deterministically render validated LLM JSON output into clean Markdown."""
    if scope == "run_debrief":
        assert isinstance(output, RunDebriefOutput)
        assert isinstance(payload, RunDebriefPayload)
        lines = [
            f"### {output.headline}",
            "",
            output.causal_summary,
            "",
            "#### Priority Actions",
        ]
        for idx, cue in enumerate(output.priority_actions, start=1):
            ref_tag = f" ({cue.hypothesis_id})" if cue.hypothesis_id else ""
            lines.append(
                f"{idx}. **{cue.segment_id}**{ref_tag}: {cue.action} "
                f"— *Target:* {cue.target_summary}"
            )
        if output.alternative_caveat:
            lines.extend(["", f"**Alternatives & Uncertainty:** {output.alternative_caveat}"])
        lines.extend(["", f"*Confidence note:* {output.confidence_note}"])
        return "\n".join(lines)

    assert isinstance(output, HypothesisVerifyOutput)
    assert isinstance(payload, HypothesisVerifyPayload)
    lines = [
        f"### {output.headline} (`{payload.status.upper()}`)",
        "",
        output.verdict_explanation,
        "",
        f"**Evidence:** {output.evidence_breakdown}",
        "",
        f"**Next Step:** {output.next_step}",
    ]
    if output.caveat:
        lines.extend(["", f"*Caveat:* {output.caveat}"])
    return "\n".join(lines)
