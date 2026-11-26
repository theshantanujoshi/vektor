"""End-to-end RunLens M1 pipeline coordinating adapters, alignment, and verification."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from runlens.adapters.trackmania.adapter import TrackmaniaAdapter
from runlens.alignment.segments import TrackSegment, compute_segment_outcomes, partition_segments
from runlens.alignment.spatial import AlignedTrajectory, align_run_to_track
from runlens.alignment.track_geometry import TrackGeometry, infer_track_geometry_from_runs
from runlens.attribution.engine import attribute_performance_gaps
from runlens.coaching.composer import CoachingReport, compose_coaching_report
from runlens.core.adapter import AdapterRegistry
from runlens.core.schema import CanonicalRun, CoachingHypothesis, SegmentOutcome
from runlens.hypothesis.loop import evaluate_hypothesis, generate_hypotheses
from runlens.storage.store import LocalRunStore


def default_registry() -> AdapterRegistry:
    registry = AdapterRegistry()
    registry.register(TrackmaniaAdapter())
    return registry


def ingest_run(
    store: LocalRunStore,
    path: Path,
    *,
    game: str = "trackmania_2020",
    player_id: str = "local_player",
    is_reference: bool = False,
    context_overrides: dict[str, Any] | None = None,
    run_id: str | None = None,
    registry: AdapterRegistry | None = None,
) -> CanonicalRun:
    """Ingest a telemetry/replay file through the game adapter and save to local store."""
    reg = registry or default_registry()
    adapter = reg.get_for_game(game)
    run = adapter.ingest_file(
        path,
        player_id=player_id,
        is_reference=is_reference,
        context_overrides=context_overrides,
    )
    if run_id is not None and run.run_id != run_id:
        run = run.model_copy(
            update={
                "run_id": run_id,
                "observations": [o.model_copy(update={"run_id": run_id}) for o in run.observations],
                "events": [e.model_copy(update={"run_id": run_id}) for e in run.events],
                "decisions": [d.model_copy(update={"run_id": run_id}) for d in run.decisions],
                "outcome": run.outcome.model_copy(update={"run_id": run_id}),
            }
        )
    store.save_run(run)
    return run


def analyze_run_against_references(
    store: LocalRunStore,
    *,
    player_run_id: str,
    reference_run_ids: list[str] | None = None,
    track_geometry: TrackGeometry | None = None,
    registry: AdapterRegistry | None = None,
) -> tuple[CoachingReport, list[CoachingHypothesis]]:
    """Run full 5-layer spatial alignment, attribution ranking, and hypothesis generation."""
    reg = registry or default_registry()
    player_run = store.load_run(player_run_id)
    comp_key = player_run.context.comparability_key()

    if reference_run_ids:
        ref_runs = [store.load_run(rid) for rid in reference_run_ids]
    else:
        ref_runs = store.list_runs(comparability_key=comp_key, is_reference=True)
    if not ref_runs:
        raise ValueError(f"No comparable reference runs found for comparability_key={comp_key}")

    for ref in ref_runs:
        if ref.context.comparability_key() != comp_key:
            raise ValueError(
                f"Reference run {ref.run_id} is not comparable to player run {player_run.run_id}"
            )

    track = track_geometry or infer_track_geometry_from_runs(ref_runs)
    segments: list[TrackSegment] = partition_segments(track)
    snapshot_id = f"snap_{player_run.run_id}_{comp_key}"
    store.save_track_snapshot(
        snapshot_id, track, segments, [r.run_id for r in ref_runs]
    )

    ref_aligned = [align_run_to_track(r, track) for r in ref_runs]
    player_aligned = align_run_to_track(player_run, track)

    # Populate Layer 3 decisions & Layer 4 segment outcomes symmetrically on the target run.
    adapter = reg.get_for_game(player_run.context.game)
    player_decisions = adapter.infer_decisions(
        player_run.context,
        player_run.events,
        player_run.observations,
        aligned=player_aligned,
        segments=segments,
    )
    player_seg_outcomes = compute_segment_outcomes(player_run, player_aligned, segments)
    enriched_player = player_run.model_copy(
        update={
            "decisions": player_decisions,
            "outcome": player_run.outcome.model_copy(
                update={"segment_outcomes": player_seg_outcomes}
            ),
        }
    )
    store.save_run(enriched_player)

    # Prior player runs on same comparability key for matched-run correlation & baseline noise.
    all_player_runs = store.list_runs(
        comparability_key=comp_key, is_reference=False, player_id=player_run.player_id
    )
    history_pairs: list[tuple[CanonicalRun, AlignedTrajectory]] = []
    for hr in all_player_runs:
        if hr.run_id != player_run.run_id:
            history_pairs.append((hr, align_run_to_track(hr, track)))

    attributions = attribute_performance_gaps(
        player_run=enriched_player,
        player_aligned=player_aligned,
        track=track,
        ref_runs=ref_runs,
        ref_aligned_list=ref_aligned,
        segments=segments,
        player_history_runs=history_pairs,
    )
    store.save_attributions(attributions)

    baseline_ids = [hr.run_id for hr, _ in history_pairs] + [enriched_player.run_id]
    hypotheses = generate_hypotheses(
        attributions=attributions,
        player_run=enriched_player,
        player_aligned=player_aligned,
        ref_runs=ref_runs,
        ref_aligned_list=ref_aligned,
        segments=segments,
        baseline_run_ids=baseline_ids,
        track=track,
        track_snapshot_id=snapshot_id,
    )
    for hyp in hypotheses:
        store.save_hypothesis(hyp)

    report = compose_coaching_report(
        player_run=enriched_player,
        ref_runs=ref_runs,
        attributions=attributions,
        hypotheses=hypotheses,
        track=track,
        player_aligned=player_aligned,
    )
    return report, hypotheses


def verify_hypothesis_on_runs(
    store: LocalRunStore,
    *,
    hypothesis_id: str,
    followup_run_ids: list[str],
    track_geometry: TrackGeometry | None = None,
) -> CoachingHypothesis:
    """Align follow-up runs and empirically test behavioral adherence + segment gain."""
    hyp = store.load_hypothesis(hypothesis_id)
    comp_key = hyp.comparability_key

    if track_geometry is not None:
        track = track_geometry
        segments = partition_segments(track)
    elif hyp.track_snapshot_id is not None:
        track, segments = store.load_track_snapshot(hyp.track_snapshot_id)
    else:
        ref_runs = store.list_runs(comparability_key=comp_key, is_reference=True)
        if not ref_runs:
            raise ValueError(
                f"No comparable reference runs found for hypothesis {hypothesis_id}"
            )
        track = infer_track_geometry_from_runs(ref_runs)
        segments = partition_segments(track)

    def _segment_outcomes_for_ids(run_ids: list[str]) -> list[SegmentOutcome]:
        outs: list[SegmentOutcome] = []
        for rid in run_ids:
            run = store.load_run(rid)
            aligned = align_run_to_track(run, track)
            outs.extend(compute_segment_outcomes(run, aligned, segments))
        return outs

    baseline_outs = _segment_outcomes_for_ids(hyp.baseline_run_ids)
    followup_outs = _segment_outcomes_for_ids(followup_run_ids)

    updated = evaluate_hypothesis(hyp, baseline_outs, followup_outs)
    store.save_hypothesis(updated)
    return updated
