"""Regression tests for immutable run archives and lifecycle-safe projections."""

from __future__ import annotations

from contextlib import contextmanager

import pytest

from vektor.adapters.trackmania.synthetic import generate_synthetic_suite
from vektor.overlay.compiler import OverlayNoReferencesError, compile_overlay_brief
from vektor.pipeline import analyze_run_against_references
from vektor.practice import PracticeService
from vektor.storage.store import LocalRunStore
from vektor.web.projections import ProjectionService


@pytest.fixture(scope="module")
def suite():
    return generate_synthetic_suite()


def test_archive_version_cannot_overwrite_a_committed_archive(tmp_path, suite):
    store = LocalRunStore(tmp_path)
    run = suite["baseline_runs"][0]
    store.save_run(run)
    old_path = next(store.obs_dir.glob("*.npz"))
    old_bytes = old_path.read_bytes()
    # Exercise archive immutability independently of the duplicate-ID policy.
    changed = run.model_copy(
        update={
            "observations": [
                o.model_copy(update={"speed_ms": o.speed_ms / 2}) for o in run.observations
            ]
        }
    )
    new_path, _ = store._save_observations_npz(changed)
    assert new_path != old_path
    assert old_path.read_bytes() == old_bytes
    assert store.load_run(run.run_id).observations == run.observations


@pytest.mark.parametrize("field", ["telemetry", "context", "outcome"])
def test_changed_run_id_is_rejected_without_mutating_analysis(tmp_path, suite, field):
    store = LocalRunStore(tmp_path)
    run = suite["baseline_runs"][0]
    for item in [*suite["refs"], run]:
        store.save_run(item)
    analyze_run_against_references(store, player_run_id=run.run_id)
    stored = store.load_run(run.run_id)
    attrs = store.list_attributions(run.run_id)
    assert attrs
    if field == "telemetry":
        changed = stored.model_copy(
            update={
                "observations": [
                    o.model_copy(update={"speed_ms": o.speed_ms / 2}) for o in stored.observations
                ]
            }
        )
    elif field == "context":
        changed = stored.model_copy(
            update={"context": stored.context.model_copy(update={"map_or_seed": "another-map"})}
        )
    else:
        changed = stored.model_copy(
            update={
                "outcome": stored.outcome.model_copy(
                    update={"total_time_ms": stored.outcome.total_time_ms / 2}
                )
            }
        )
    with pytest.raises(ValueError, match="already exists"):
        store.save_run(changed)
    assert store.load_run(run.run_id) == stored
    assert store.list_attributions(run.run_id) == attrs


def test_failed_new_save_does_not_leave_archive(tmp_path, suite, monkeypatch):
    store = LocalRunStore(tmp_path)

    @contextmanager
    def fail_tx():
        raise RuntimeError("injected SQL failure")
        yield

    monkeypatch.setattr(store, "_write_tx", fail_tx)
    with pytest.raises(RuntimeError, match="injected SQL"):
        store.save_run(suite["refs"][0])
    assert list(store.obs_dir.iterdir()) == []


def test_overlay_and_cached_projection_stop_using_excluded_references(tmp_path, suite):
    store = LocalRunStore(tmp_path)
    run = suite["baseline_runs"][0]
    for item in [*suite["refs"], run]:
        store.save_run(item)
    analyze_run_against_references(store, player_run_id=run.run_id)
    svc = ProjectionService(store)
    assert svc.build_run_projection(run.run_id).track is not None
    practice = PracticeService(base_dir=tmp_path, run_store=store)
    for ref in suite["refs"]:
        practice.exclude_run(ref.run_id, reason="retired")
    with pytest.raises(OverlayNoReferencesError):
        compile_overlay_brief(store, map_uid=run.context.map_or_seed)
    projection = svc.build_run_projection(run.run_id)
    assert projection.track is None
    assert projection.report is None
    with pytest.raises(ValueError, match="eligible"):
        svc.build_run_projection(run.run_id, reference_run_ids=[suite["refs"][0].run_id])
    svc.close()


def test_partial_archive_write_leaves_committed_run_intact(tmp_path, suite, monkeypatch):
    import vektor.storage.store as storage

    store = LocalRunStore(tmp_path)
    run = suite["refs"][0]
    store.save_run(run)
    original = next(store.obs_dir.glob("*.npz"))
    original_bytes = original.read_bytes()

    def interrupted(archive, **arrays):
        archive.write(b"partial zip")
        raise OSError("interrupted")

    monkeypatch.setattr(storage.np, "savez_compressed", interrupted)
    with pytest.raises(OSError, match="interrupted"):
        store._save_observations_npz(run)
    assert original.read_bytes() == original_bytes
    assert list(store.obs_dir.iterdir()) == [original]
    assert store.load_run(run.run_id) == run


@pytest.mark.parametrize("legacy", [False, True])
def test_delete_owned_archive_and_preserve_unrelated_file(tmp_path, suite, legacy):
    from vektor.storage.store import _safe_npz_stem

    store = LocalRunStore(tmp_path)
    run = suite["refs"][0]
    store.save_run(run)
    archive = next(store.obs_dir.glob("*.npz"))
    if legacy:
        old_path = store.obs_dir / (_safe_npz_stem(run.run_id) + ".npz")
        archive.rename(old_path)
        with store._write_tx() as conn:
            conn.execute("UPDATE runs SET obs_npz_path=?", (str(old_path),))
        archive = old_path
    unrelated = store.obs_dir / "unowned.npz"
    unrelated.write_bytes(b"keep me")
    service = PracticeService(base_dir=tmp_path, run_store=store)
    result = service.delete_run(run.run_id)
    assert result.obs_npz_status == "unlinked"
    assert not archive.exists()
    assert unrelated.read_bytes() == b"keep me"


def test_orphan_cleanup_preserves_referenced_archives_and_bounds_work(tmp_path, suite):
    store = LocalRunStore(tmp_path)
    run = suite["refs"][0]
    store.save_run(run)
    orphan, _ = store._save_observations_npz(run)
    assert store.cleanup_observation_orphans(limit=0) == 0
    assert orphan.exists()
    assert store.cleanup_observation_orphans(limit=100) == 1
    assert not orphan.exists()
    assert store.load_run(run.run_id) == run


def test_overlay_pending_refs_and_practice_readiness_fail_closed(tmp_path, suite):
    import sqlite3

    from vektor.practice.tombstones import TombstoneReadinessError

    store = LocalRunStore(tmp_path)
    for run in [*suite["refs"], suite["baseline_runs"][0]]:
        store.save_run(run)
    service = PracticeService(base_dir=tmp_path, run_store=store)
    for run in suite["refs"]:
        service.practice_store.set_curation(run.run_id, "deleting")
    with pytest.raises(OverlayNoReferencesError):
        compile_overlay_brief(store, map_uid=run.context.map_or_seed)
    with sqlite3.connect(tmp_path / "practice.db") as conn:
        conn.execute("DROP TABLE run_curations")
    with pytest.raises(TombstoneReadinessError):
        compile_overlay_brief(store, map_uid=run.context.map_or_seed)
    svc = ProjectionService(store)
    with pytest.raises(TombstoneReadinessError):
        svc.build_run_projection(suite["baseline_runs"][0].run_id)
    svc.close()


def test_cached_snapshot_cannot_hide_ineligible_geometry_line(tmp_path, suite):
    import json

    store = LocalRunStore(tmp_path)
    run = suite["baseline_runs"][0]
    refs = suite["refs"]
    for item in [*refs, run]:
        store.save_run(item)
    analyze_run_against_references(store, player_run_id=run.run_id)
    snapshot_id = f"snap_{run.run_id}_{run.context.comparability_key()}"
    service = PracticeService(base_dir=tmp_path, run_store=store)
    excluded = refs[-1].run_id
    service.exclude_run(excluded, reason="retired")
    # Even a legacy/inconsistent snapshot that omits a citation in its metadata
    # must not smuggle that run through a racing line's embedded run_ids.
    with store._write_tx() as conn:
        conn.execute(
            "UPDATE track_snapshots SET reference_run_ids_json=? WHERE snapshot_id=?",
            (json.dumps([ref.run_id for ref in refs[:-1]]), snapshot_id),
        )
    brief = compile_overlay_brief(store, map_uid=run.context.map_or_seed)
    svc = ProjectionService(store)
    projection = svc.build_run_projection(run.run_id)
    assert projection.track is not None
    assert all(excluded not in line.run_ids for line in projection.track.valid_lines)
    assert brief.cues == []
    svc.close()


def test_duplicate_source_preserves_analyzed_decisions_and_outcomes(tmp_path, suite):
    store = LocalRunStore(tmp_path)
    raw = suite["baseline_runs"][0]
    for item in [*suite["refs"], raw]:
        store.save_run(item)
    analyze_run_against_references(store, player_run_id=raw.run_id)
    analyzed = store.load_run(raw.run_id)
    assert analyzed.outcome.segment_outcomes
    store.save_run(raw)
    assert store.load_run(raw.run_id) == analyzed


def test_replacing_reference_cannot_change_other_runs_snapshot_citations(tmp_path, suite):
    store = LocalRunStore(tmp_path)
    target = suite["baseline_runs"][0]
    for item in [*suite["refs"], target]:
        store.save_run(item)
    analyze_run_against_references(store, player_run_id=target.run_id)
    before = store.list_attributions(target.run_id)
    ref = suite["refs"][0]
    changed = ref.model_copy(
        update={
            "observations": [
                obs.model_copy(update={"speed_ms": obs.speed_ms / 2}) for obs in ref.observations
            ]
        }
    )
    with pytest.raises(ValueError, match="already exists"):
        store.save_run(changed, analysis_update=True)
    assert store.load_run(ref.run_id) == ref
    assert store.list_attributions(target.run_id) == before


def test_archive_read_completes_before_concurrent_delete(tmp_path, suite, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    store = LocalRunStore(tmp_path)
    run = suite["refs"][0]
    store.save_run(run)
    service = PracticeService(base_dir=tmp_path, run_store=store)
    archive = next(store.obs_dir.glob("*.npz"))
    reader_paused = Event()
    release_reader = Event()
    delete_started = Event()
    loader = store._load_observations_npz

    def paused_loader(*args):
        reader_paused.set()
        assert release_reader.wait(5)
        return loader(*args)

    monkeypatch.setattr(store, "_load_observations_npz", paused_loader)

    def delete():
        delete_started.set()
        return service.delete_run(run.run_id)

    with ThreadPoolExecutor(max_workers=2) as executor:
        reader = executor.submit(store.load_run, run.run_id)
        assert reader_paused.wait(5)
        deletion = executor.submit(delete)
        try:
            assert delete_started.wait(5)
            assert not deletion.done()
            assert archive.exists()
        finally:
            release_reader.set()
        assert reader.result(timeout=5) == run
        assert deletion.result(timeout=5).obs_npz_status == "unlinked"
    assert not archive.exists()


def test_reparsed_duplicate_keeps_original_import_timestamp(tmp_path, suite):
    from datetime import timedelta

    store = LocalRunStore(tmp_path)
    run = suite["refs"][0]
    store.save_run(run)
    reparsed = run.model_copy(update={"created_at": run.created_at + timedelta(hours=1)})
    store.save_run(reparsed)
    assert store.load_run(run.run_id) == run


def test_bounded_orphan_cleanup_advances_past_referenced_entries(tmp_path, suite, monkeypatch):
    from types import SimpleNamespace

    import vektor.storage.store as storage

    store = LocalRunStore(tmp_path)
    for run in suite["refs"]:
        store.save_run(run)
    monkeypatch.setattr(storage.uuid, "uuid4", lambda: SimpleNamespace(hex="f" * 32))
    orphan, _ = store._save_observations_npz(suite["refs"][0])
    for _ in range(len(suite["refs"]) + 2):
        store.cleanup_observation_orphans(limit=1)
    assert not orphan.exists()
    assert all(store.load_run(run.run_id) == run for run in suite["refs"])
