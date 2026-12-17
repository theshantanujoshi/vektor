"""Narration must not resurrect references retired after analysis."""

import pytest

from vektor.adapters.trackmania.synthetic import generate_synthetic_suite
from vektor.narrator.payloads import RunNotAnalyzedError, build_run_debrief_payload
from vektor.pipeline import analyze_run_against_references
from vektor.practice.service import PracticeService
from vektor.storage.store import LocalRunStore


def test_narration_rejects_analysis_citing_excluded_references(tmp_path):
    suite = generate_synthetic_suite()
    store = LocalRunStore(tmp_path)
    target = suite["baseline_runs"][0]
    for run in [*suite["refs"], target]:
        store.save_run(run)
    analyze_run_against_references(store, player_run_id=target.run_id)
    practice = PracticeService(base_dir=tmp_path, run_store=store)
    practice.exclude_run(suite["refs"][0].run_id, reason="retired reference")
    with pytest.raises(RunNotAnalyzedError, match="reference"):
        build_run_debrief_payload(store, target.run_id)


def test_narration_rejects_cached_geometry_with_retired_line_citations(tmp_path):
    suite = generate_synthetic_suite()
    store = LocalRunStore(tmp_path)
    target = suite["baseline_runs"][0]
    refs = suite["refs"]
    for run in [*refs, target]:
        store.save_run(run)
    analyze_run_against_references(store, player_run_id=target.run_id)
    # A legacy snapshot can contain more citations than its attribution metadata.
    store.save_attributions([
        attr.model_copy(update={"reference_run_ids": [refs[0].run_id]})
        for attr in store.list_attributions(target.run_id)
    ])
    practice = PracticeService(base_dir=tmp_path, run_store=store)
    for ref in refs[1:]:
        practice.exclude_run(ref.run_id, reason="retired reference")
    payload = build_run_debrief_payload(store, target.run_id)
    assert payload.matched_line_id == "1_matched_refs"
