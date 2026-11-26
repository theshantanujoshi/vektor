"""Unit tests for the M2-A read-only projection seam over frozen M1 storage and math."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from runlens.adapters.trackmania.synthetic import (
    build_synthetic_circuit_geometry,
    generate_synthetic_suite,
    simulate_synthetic_run,
)
from runlens.alignment.segments import compute_segment_outcomes, partition_segments
from runlens.alignment.spatial import align_run_to_track
from runlens.coaching.composer import compose_coaching_report
from runlens.pipeline import analyze_run_against_references
from runlens.storage.store import LocalRunStore
from runlens.web.projections import ProjectionService


def test_projection_service_matches_m1_math_and_preserves_db(tmp_path: Path) -> None:
    suite = generate_synthetic_suite()
    refs = suite["refs"]
    base_runs = suite["baseline_runs"]
    track = build_synthetic_circuit_geometry(suite["spec"], refs)  # type: ignore[arg-type]

    store = LocalRunStore(tmp_path / "store")
    for r in [*refs, *base_runs]:  # type: ignore[misc]
        store.save_run(r)

    target = base_runs[-1]  # type: ignore[index]
    direct_report, direct_hyps = analyze_run_against_references(
        store,
        player_run_id=target.run_id,
        reference_run_ids=[r.run_id for r in refs],  # type: ignore[union-attr]
        track_geometry=track,
    )

    proj_svc = ProjectionService(store)
    proj = proj_svc.build_run_projection(target.run_id)

    assert proj.track is not None
    assert proj.aligned is not None
    assert proj.report is not None
    assert proj.track.map_or_seed == target.context.map_or_seed
    assert len(proj.track.centerline_xz) == len(proj.track.s_grid_m)
    assert len(proj.track.left_boundary_xz) == len(proj.track.s_grid_m)
    assert len(proj.track.right_boundary_xz) == len(proj.track.s_grid_m)

    # Exact parity against M1 alignment + report composition.
    direct_aligned = align_run_to_track(target, track)
    segments = partition_segments(track)
    direct_outcomes = compute_segment_outcomes(target, direct_aligned, segments)
    recomputed_report = compose_coaching_report(
        player_run=target,
        ref_runs=refs,  # type: ignore[arg-type]
        attributions=store.list_attributions(target.run_id),
        hypotheses=direct_hyps,
        track=track,
        player_aligned=direct_aligned,
    )

    assert proj.aligned.matched_line_id == direct_aligned.matched_line_id
    assert np.allclose(proj.aligned.cum_delta_ms, direct_aligned.cum_delta_ms)
    assert np.allclose(proj.aligned.speed_delta_kmh, direct_aligned.speed_delta_kmh)
    assert len(proj.segment_outcomes) == len(direct_outcomes)
    assert proj.report.total_deficit_ms == recomputed_report.total_deficit_ms
    assert direct_report.total_deficit_ms == proj.report.total_deficit_ms
    assert "Most supported explanation" in proj.report.summary_markdown


def test_projection_service_preview_dnf_and_stride(tmp_path: Path) -> None:
    suite = generate_synthetic_suite()
    refs = suite["refs"]
    clean = simulate_synthetic_run(
        suite["spec"], run_id="dnf_proj", player_id="p1", scenario="ref_pro", seed=21  # type: ignore[arg-type]
    )
    dnf_run = clean.model_copy(
        update={
            "observations": clean.observations[: len(clean.observations) // 2],
        }
    )

    store = LocalRunStore(tmp_path / "store")
    # Without references yet, projection degrades cleanly without errors or DB writes.
    store.save_run(dnf_run)
    svc = ProjectionService(store)
    no_ref_proj = svc.build_run_projection("dnf_proj")
    assert no_ref_proj.track is None
    assert no_ref_proj.aligned is None
    assert no_ref_proj.attributions == []

    # With comparable reference runs, unanalyzed DNF preview aligns and obeys stride.
    for r in refs:  # type: ignore[attr-defined]
        store.save_run(r)
    preview = svc.build_run_projection("dnf_proj", sample_step_m=5)
    assert preview.track is not None
    assert preview.aligned is not None
    assert preview.aligned.completed_track is False
    assert preview.aligned.coverage_ratio < 0.75
    assert len(preview.aligned.s_grid_m) < len(clean.observations)
    assert store.list_attributions("dnf_proj") == []
