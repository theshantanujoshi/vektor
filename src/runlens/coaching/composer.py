"""Deterministic coaching report and training plan builder."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

import numpy as np
from pydantic import BaseModel, ConfigDict

from runlens.core.schema import CanonicalRun, CoachingHypothesis, PerformanceAttribution

if TYPE_CHECKING:
    from runlens.alignment.spatial import AlignedTrajectory
    from runlens.alignment.track_geometry import TrackGeometry


class TrainingDrill(BaseModel):
    """Concrete, prioritized practice drill tied to measurable predicates."""

    model_config = ConfigDict(frozen=True)

    priority: int
    segment_id: str
    focus_factor: str
    target_metrics: list[str]
    estimated_gain_ms_range: tuple[float, float]
    instruction: str


class CoachingReport(BaseModel):
    """Structured coaching synthesis strictly backed by deterministic measurements."""

    model_config = ConfigDict(frozen=True)

    report_id: str
    player_run_id: str
    reference_run_ids: list[str]
    comparability_key: str
    total_deficit_ms: float
    attributions: list[PerformanceAttribution]
    hypotheses: list[CoachingHypothesis]
    training_plan: list[TrainingDrill]
    summary_markdown: str


class NarratorBackend(Protocol):
    """Seam allowing an optional post-run local LLM narrator in M2+ without altering math."""

    def render_summary(
        self,
        *,
        total_deficit_ms: float,
        attributions: list[PerformanceAttribution],
        hypotheses: list[CoachingHypothesis],
        drills: list[TrainingDrill],
    ) -> str:
        ...


class DeterministicCoachNarrator:
    """Zero-LLM deterministic formatter preserving hypothesis-ranking language."""

    def render_summary(
        self,
        *,
        total_deficit_ms: float,
        attributions: list[PerformanceAttribution],
        hypotheses: list[CoachingHypothesis],
        drills: list[TrainingDrill],
    ) -> str:
        lines = [
            f"Total run gap vs. matched reference line: {total_deficit_ms:+.0f} ms.",
            "",
            "## Ranked Performance Attribution Hypotheses",
        ]
        for attr in attributions:
            if attr.rank == 1:
                lines.append(f"- **{attr.segment_id}**: {attr.explanation_summary}")
            else:
                lines.append(f"  - *Alternative*: {attr.explanation_summary}")

        if drills:
            lines.append("")
            lines.append("## Prioritized Practice Plan")
            for drill in drills:
                lo, hi = drill.estimated_gain_ms_range
                lines.append(
                    f"{drill.priority}. **{drill.segment_id}** "
                    f"(est. recoverable {lo:.0f}–{hi:.0f} ms): {drill.instruction}"
                )
        return "\n".join(lines)


def compose_coaching_report(
    *,
    player_run: CanonicalRun,
    ref_runs: list[CanonicalRun],
    attributions: list[PerformanceAttribution],
    hypotheses: list[CoachingHypothesis],
    narrator: NarratorBackend | None = None,
    track: TrackGeometry | None = None,
    player_aligned: AlignedTrajectory | None = None,
) -> CoachingReport:
    """Assemble verified attributions, hypotheses, and drills into a CoachingReport."""
    comparable_refs = ref_runs
    if track is not None and player_aligned is not None:
        matched_line = next(
            (line for line in track.valid_lines if line.line_id == player_aligned.matched_line_id),
            None,
        )
        if matched_line is not None:
            matched_ids = set(matched_line.run_ids)
            comparable_refs = [r for r in ref_runs if r.run_id in matched_ids] or ref_runs

    ref_median_total = float(np.median([r.outcome.total_time_ms for r in comparable_refs]))
    total_deficit_ms = float(player_run.outcome.total_time_ms - ref_median_total)

    drills: list[TrainingDrill] = []
    for idx, hyp in enumerate(hypotheses, start=1):
        targets = [
            f"{p.metric_key} {p.operator} {p.target_low} {p.unit} (baseline {p.baseline_value})"
            for p in hyp.target_predicates
        ]
        drills.append(
            TrainingDrill(
                priority=idx,
                segment_id=hyp.segment_id,
                focus_factor=hyp.statement,
                target_metrics=targets,
                estimated_gain_ms_range=(hyp.expected_gain_ms_low, hyp.expected_gain_ms_high),
                instruction=hyp.recommended_drill,
            )
        )

    backend = narrator or DeterministicCoachNarrator()
    summary_md = backend.render_summary(
        total_deficit_ms=total_deficit_ms,
        attributions=attributions,
        hypotheses=hypotheses,
        drills=drills,
    )

    return CoachingReport(
        report_id=f"rep_{player_run.run_id}",
        player_run_id=player_run.run_id,
        reference_run_ids=[r.run_id for r in comparable_refs],
        comparability_key=player_run.context.comparability_key(),
        total_deficit_ms=total_deficit_ms,
        attributions=attributions,
        hypotheses=hypotheses,
        training_plan=drills,
        summary_markdown=summary_md,
    )
