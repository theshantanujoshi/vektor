"""Unit tests for Slice 1 protected storage, watcher, and status-transition primitives."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

import pytest

import vektor.pipeline as pipeline_mod
import vektor.storage.store as store_mod
from vektor.adapters.trackmania.synthetic import generate_synthetic_suite, simulate_synthetic_run
from vektor.alignment.segments import partition_segments
from vektor.alignment.track_geometry import infer_track_geometry_from_runs
from vektor.core.schema import (
    AttributionFactor,
    BehaviorPredicate,
    CoachingHypothesis,
    DataSource,
    HypothesisStatus,
    PerformanceAttribution,
    Provenance,
)
from vektor.pipeline import (
    RunPendingDeletionError,
    analyze_run_against_references,
    verify_hypothesis_on_runs,
)
from vektor.practice.fingerprint import compute_canonical_telemetry_sha256
from vektor.practice.tombstones import (
    ensure_lifecycle_guard_schema,
    ensure_tombstones_schema,
)
from vektor.storage.store import (
    HypothesisTransitionConflictError,
    LocalRunStore,
    ReferenceCitationError,
)
from vektor.watcher.db import WatchedSourceRecord, WatcherStore, normalize_path_str
from vektor.watcher.service import TelemetryWatcherService


def _write_minimal_openplanet(path: Path, *, run_id: str, map_uid: str = "UID_WATCH") -> None:
    meta = {
        "type": "metadata",
        "run_id": run_id,
        "map_uid": map_uid,
        "map_name": "Watch Track",
        "player_id": "op_player",
        "game_version": "2026.1.0",
        "ruleset": "standard_no_tas",
    }
    frames = [
        {
            "t_ms": i * 20,
            "pos": [0.0, 0.5, i * 0.6],
            "vel": [0.0, 0.0, 30.0],
            "speed_ms": 30.0,
            "heading": [0.0, 0.0, 1.0],
            "up": [0.0, 1.0, 0.0],
            "steer": 0.0,
            "throttle": 1.0,
            "brake": 0.0,
            "gear": 3,
            "rpm": 7200.0,
            "fl_surface": "Asphalt",
            "fl_slip": 0.02,
            "ground_contact": True,
        }
        for i in range(6)
    ]
    path.write_text(
        "\n".join([json.dumps(meta), *(json.dumps(f) for f in frames)]) + "\n",
        encoding="utf-8",
    )


def _assert_vektor_referential_integrity(store: LocalRunStore) -> None:
    with sqlite3.connect(store.db_path) as conn:
        conn.row_factory = sqlite3.Row
        run_ids = {str(r["run_id"]) for r in conn.execute("SELECT run_id FROM runs").fetchall()}
        snap_ids = {
            str(r["snapshot_id"])
            for r in conn.execute("SELECT snapshot_id FROM track_snapshots").fetchall()
        }
        attr_ids: set[str] = set()
        for arow in conn.execute("SELECT attribution_id FROM attributions").fetchall():
            attr_ids.add(str(arow["attribution_id"]))
        for arow in conn.execute("SELECT target_run_id, payload_json FROM attributions").fetchall():
            assert str(arow["target_run_id"]) in run_ids
            payload = json.loads(arow["payload_json"])
            assert len(payload["reference_run_ids"]) >= 1
            for rid in payload["reference_run_ids"]:
                assert rid in run_ids
        for srow in conn.execute(
            "SELECT reference_run_ids_json, payload_json FROM track_snapshots"
        ).fetchall():
            refs = json.loads(srow["reference_run_ids_json"])
            assert len(refs) >= 1
            for rid in refs:
                assert rid in run_ids
            payload = json.loads(srow["payload_json"])
            assert len(payload["valid_lines"]) >= 1
            for line in payload["valid_lines"]:
                assert len(line["run_ids"]) >= 1
                for rid in line["run_ids"]:
                    assert rid in run_ids
        for hrow in conn.execute("SELECT payload_json FROM hypotheses").fetchall():
            hyp = CoachingHypothesis.model_validate_json(hrow["payload_json"])
            assert hyp.attribution_id in attr_ids
            for eid in hyp.provenance.evidence_refs:
                assert eid in attr_ids
            assert len(hyp.baseline_run_ids) >= 1
            for bid in hyp.baseline_run_ids:
                assert bid in run_ids
            for fid in hyp.followup_run_ids:
                assert fid in run_ids
            if hyp.track_snapshot_id is not None:
                assert hyp.track_snapshot_id in snap_ids


def test_set_run_reference_non_retroactive_and_missing_key(tmp_path: Path) -> None:
    suite = generate_synthetic_suite()
    store = LocalRunStore(tmp_path / "store")
    p_run = suite["baseline_runs"][0]  # type: ignore[index]
    store.save_run(p_run)

    with pytest.raises(KeyError):
        store.set_run_reference("missing_run", True)

    promoted = store.set_run_reference(p_run.run_id, True)
    assert promoted.context.is_reference is True
    assert store.load_run(p_run.run_id).context.is_reference is True

    demoted = store.set_run_reference(p_run.run_id, False)
    assert demoted.context.is_reference is False
    assert store.load_run(p_run.run_id).context.is_reference is False


def test_delete_run_cited_guard_multi_ref_pruning_and_final_ref_cascade(tmp_path: Path) -> None:
    suite = generate_synthetic_suite()
    refs = suite["refs"]  # type: ignore[index]
    base_runs = suite["baseline_runs"]  # type: ignore[index]
    ref_1, ref_2 = refs[0], refs[1]
    player_1 = base_runs[0]

    store = LocalRunStore(tmp_path / "store")
    store.save_run(ref_1)
    store.save_run(ref_2)
    store.save_run(player_1)

    analyze_run_against_references(
        store,
        player_run_id=player_1.run_id,
        reference_run_ids=[ref_1.run_id, ref_2.run_id],
    )

    # Guard: force=False rejects without modifying DB.
    before_attrs = store.list_attributions(player_1.run_id)
    before_hyps = store.list_hypotheses()
    with pytest.raises(ReferenceCitationError):
        store.delete_run(ref_1.run_id, force=False)
    assert store.load_run(ref_1.run_id).run_id == ref_1.run_id
    assert len(store.list_attributions(player_1.run_id)) == len(before_attrs)
    assert len(store.list_hypotheses()) == len(before_hyps)

    # Multi-ref force=True delete of ref_1 prunes snapshots & attributions preserving ref_2 cleanly.
    rep1 = store.delete_run(ref_1.run_id, force=True)
    assert rep1.deleted is True
    assert len(rep1.updated_attribution_ids) == len(before_attrs)
    assert rep1.cascaded_attribution_ids == ()
    assert len(rep1.updated_snapshot_ids) == 1
    assert rep1.deleted_snapshot_ids == ()
    assert rep1.cascaded_hypothesis_ids == ()

    after_attrs = store.list_attributions(player_1.run_id)
    for attr in after_attrs:
        assert attr.reference_run_ids == [ref_2.run_id]
        assert attr.provenance.note is not None
        assert f"reference_pruned:{ref_1.run_id}" in attr.provenance.note

    snap_id = before_hyps[0].track_snapshot_id
    assert snap_id is not None
    loaded_track, _ = store.load_track_snapshot(snap_id)
    assert loaded_track.valid_lines
    for line in loaded_track.valid_lines:
        assert ref_1.run_id not in line.run_ids
    _assert_vektor_referential_integrity(store)

    # Final cited-ref force=True delete cascades attrs, snapshot & dependent hyps
    # while leaving player_1 intact.
    rep2 = store.delete_run(ref_2.run_id, force=True)
    assert rep2.deleted is True
    assert len(rep2.cascaded_attribution_ids) == len(before_attrs)
    assert snap_id in rep2.deleted_snapshot_ids
    assert set(rep2.cascaded_hypothesis_ids) == {h.hypothesis_id for h in before_hyps}
    assert store.list_attributions(player_1.run_id) == []
    assert store.list_hypotheses() == []
    assert store.load_run(player_1.run_id).run_id == player_1.run_id
    _assert_vektor_referential_integrity(store)


def test_delete_run_prunes_surviving_hypothesis_secondary_evidence_refs(tmp_path: Path) -> None:
    suite = generate_synthetic_suite()
    refs = suite["refs"]  # type: ignore[index]
    p_a, p_b = suite["baseline_runs"][0], suite["baseline_runs"][1]  # type: ignore[index]

    store = LocalRunStore(tmp_path / "store")
    store.save_run(refs[0])
    store.save_run(p_a)
    store.save_run(p_b)

    analyze_run_against_references(
        store, player_run_id=p_a.run_id, reference_run_ids=[refs[0].run_id]
    )
    analyze_run_against_references(
        store, player_run_id=p_b.run_id, reference_run_ids=[refs[0].run_id]
    )

    attrs_a = store.list_attributions(p_a.run_id)
    attrs_b = store.list_attributions(p_b.run_id)
    assert attrs_a and attrs_b

    # Attach secondary evidence_ref pointing to p_b's attribution onto a hypothesis whose primary
    # attribution belongs to p_a.
    attrs_a_ids = {a.attribution_id for a in attrs_a}
    hyps_a = [h for h in store.list_hypotheses() if h.attribution_id in attrs_a_ids]
    assert hyps_a
    target_h = hyps_a[0]
    with_secondary = target_h.model_copy(
        update={
            "baseline_run_ids": [p_a.run_id, p_b.run_id],
            "provenance": target_h.provenance.model_copy(
                update={"evidence_refs": [target_h.attribution_id, attrs_b[0].attribution_id]}
            ),
        }
    )
    store.save_hypothesis(with_secondary)

    rep = store.delete_run(p_b.run_id)
    assert target_h.hypothesis_id in rep.pruned_hypothesis_ids
    reloaded = store.load_hypothesis(target_h.hypothesis_id)
    assert reloaded.baseline_run_ids == [p_a.run_id]
    assert reloaded.provenance.evidence_refs == [target_h.attribution_id]
    assert (
        reloaded.provenance.note is not None
        and f"pruned_evidence_refs:{attrs_b[0].attribution_id}" in reloaded.provenance.note
    )
    _assert_vektor_referential_integrity(store)


def test_delete_run_rolls_back_atomically_on_mid_transaction_failure(tmp_path: Path) -> None:
    suite = generate_synthetic_suite()
    refs = suite["refs"]  # type: ignore[index]
    p_a, p_b = suite["baseline_runs"][0], suite["baseline_runs"][1]  # type: ignore[index]

    store = LocalRunStore(tmp_path / "store")
    store.save_run(refs[0])
    store.save_run(p_a)
    store.save_run(p_b)

    analyze_run_against_references(
        store, player_run_id=p_a.run_id, reference_run_ids=[refs[0].run_id]
    )
    analyze_run_against_references(
        store, player_run_id=p_b.run_id, reference_run_ids=[refs[0].run_id]
    )

    attrs_a_before = store.list_attributions(p_a.run_id)
    hyps_before = store.list_hypotheses()

    # Corrupt surviving attribution row for p_a (parsed AFTER initial DELETEs of p_b!).
    with sqlite3.connect(store.db_path) as conn:
        conn.execute(
            "UPDATE attributions SET payload_json = ? WHERE target_run_id = ?",
            ("{corrupt-json", p_a.run_id),
        )

    with pytest.raises(ValueError):
        store.delete_run(p_b.run_id, force=True)

    # Full rollback: p_b run, p_b attributions, snapshots, and all hypotheses remain intact!
    assert store.load_run(p_b.run_id).run_id == p_b.run_id
    assert len(store.list_attributions(p_b.run_id)) > 0
    assert len(store.list_hypotheses()) == len(hyps_before)
    assert len(attrs_a_before) > 0


def test_transition_hypothesis_status_and_excluded_weakness_summary(tmp_path: Path) -> None:
    suite = generate_synthetic_suite()
    refs = suite["refs"]  # type: ignore[index]
    p1, p2 = suite["baseline_runs"][0], suite["baseline_runs"][1]  # type: ignore[index]

    store = LocalRunStore(tmp_path / "store")
    store.save_run(refs[0])
    store.save_run(p1)
    store.save_run(p2)
    analyze_run_against_references(
        store, player_run_id=p1.run_id, reference_run_ids=[refs[0].run_id]
    )
    analyze_run_against_references(
        store, player_run_id=p2.run_id, reference_run_ids=[refs[0].run_id]
    )

    hid = store.list_hypotheses()[0].hypothesis_id
    for terminal in (
        HypothesisStatus.SUPPORTED,
        HypothesisStatus.REFUTED,
        HypothesisStatus.INCONCLUSIVE,
        HypothesisStatus.NOT_EXECUTED,
    ):
        with pytest.raises(ValueError, match="cannot be set directly"):
            store.transition_hypothesis_status(hid, terminal)

    with pytest.raises(HypothesisTransitionConflictError):
        store.transition_hypothesis_status(
            hid, HypothesisStatus.TESTING, allowed_from={HypothesisStatus.TESTING}
        )

    t_hyp = store.transition_hypothesis_status(
        hid, HypothesisStatus.TESTING, allowed_from={HypothesisStatus.PROPOSED}
    )
    assert t_hyp.status == HypothesisStatus.TESTING
    p_hyp = store.transition_hypothesis_status(hid, HypothesisStatus.PROPOSED)
    assert p_hyp.status == HypothesisStatus.PROPOSED

    comp_key = p1.context.comparability_key()
    all_summary = store.get_player_weakness_summary(
        player_id=p1.player_id, comparability_key=comp_key
    )
    filtered_summary = store.get_player_weakness_summary(
        player_id=p1.player_id,
        comparability_key=comp_key,
        excluded_run_ids={p2.run_id},
    )
    assert sum(int(v["count"]) for v in filtered_summary.values()) < sum(
        int(v["count"]) for v in all_summary.values()
    )


def test_watcher_store_and_service_tombstone_and_deleting_ref_guards(tmp_path: Path) -> None:
    home = tmp_path / "home"
    drop = tmp_path / "drop"
    drop.mkdir(parents=True, exist_ok=True)
    run_store = LocalRunStore(home)
    wstore = WatcherStore(home)

    f1 = drop / "r_del.jsonl"
    _write_minimal_openplanet(f1, run_id="r_del")
    wstore.upsert_source(drop, label="Drop", role="player", auto_analyze=False)
    svc = TelemetryWatcherService(run_store=run_store, watcher_store=wstore, settle_seconds=0.01)
    svc.run_once(wait_for_settle=True)
    rec1 = wstore.get_receipt(f1)
    assert rec1 is not None and rec1.status == "ingested"

    # Mark ignored due to deletion & confirm BOTH bulk and explicit retry skip deleted tombstones.
    marked = wstore.mark_receipt_ignored_by_run_id("r_del")
    assert len(marked) == 1
    assert wstore.reset_receipts_for_retry(source_paths=None) == []
    assert wstore.reset_receipts_for_retry(source_paths=[str(f1)]) == []
    assert wstore.reset_receipts_for_retry(source_paths=[]) == []
    rec_after_retry = wstore.get_receipt(f1)
    assert rec_after_retry is not None
    assert rec_after_retry.status == "ignored"
    assert rec_after_retry.last_error == "deleted_by_operator"

    # Mixed explicit batch resets non-deleted failed receipt while leaving deleted receipt ignored.
    f_fail = drop / "failed_only.jsonl"
    f_fail.write_text("{corrupt\n", encoding="utf-8")
    svc.run_once(wait_for_settle=True)
    rec_fail = wstore.get_receipt(f_fail)
    assert rec_fail is not None and rec_fail.status == "failed"
    retried = wstore.reset_receipts_for_retry(source_paths=[str(f1), str(f_fail)])
    assert retried == [normalize_path_str(f_fail)]
    assert wstore.get_receipt(f1).status == "ignored"  # type: ignore[union-attr]
    assert wstore.get_receipt(f_fail).status == "pending_settle"  # type: ignore[union-attr]
    # Restore f_fail out of drop dir so subsequent scans remain clean.
    f_fail.unlink(missing_ok=True)

    # Pre-Stage-2 cancel rollback restores to ingested, and requeue resets to pending_settle.
    assert wstore.restore_deleted_receipts_by_run_id("r_del") == marked
    assert wstore.get_receipt(f1).status == "ingested"  # type: ignore[union-attr]
    wstore.mark_receipt_ignored_by_run_id("r_del")
    assert wstore.reset_deleted_receipts_by_run_ids(["r_del"]) == marked
    assert wstore.get_receipt(f1).status == "pending_settle"  # type: ignore[union-attr]

    # Watcher catches tombstone -> status='ignored', last_error='deleted_by_operator'.
    probe_run = run_store.load_run("r_del")
    t_sha = compute_canonical_telemetry_sha256(probe_run)
    comp_key = probe_run.context.comparability_key()
    with sqlite3.connect(home / "practice.db") as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("BEGIN IMMEDIATE")
        ensure_tombstones_schema(conn)
        ensure_lifecycle_guard_schema(conn)
        conn.execute(
            """
            INSERT INTO deleted_tombstones (
                tombstone_id, run_id, comparability_key, telemetry_sha256,
                reason, deleted_at, status, created_at
            ) VALUES (
                't1', 'r_del', ?, ?, 'deleted_by_operator',
                '2026-01-01T00:00:00Z', 'active', '2026-01-01T00:00:00Z'
            )
            """,
            (comp_key, t_sha),
        )
        conn.execute("COMMIT")
    run_store.delete_run("r_del")
    f2 = drop / "r_reup.jsonl"
    _write_minimal_openplanet(f2, run_id="r_reup")
    svc.run_once(wait_for_settle=True)
    rec2 = wstore.get_receipt(f2)
    assert rec2 is not None
    assert rec2.status == "ignored"
    assert rec2.last_error == "deleted_by_operator"

    # auto_analyze skips pending-deletion sole reference -> analysis_status == 'skipped_no_refs'.
    f_ref = drop / "r_ref.jsonl"
    _write_minimal_openplanet(f_ref, run_id="r_ref")
    f_p = drop / "r_p.jsonl"
    f_p.write_text(
        f_ref.read_text(encoding="utf-8")
        .replace('"run_id": "r_ref"', '"run_id": "r_p"')
        .replace('"speed_ms": 30.0', '"speed_ms": 28.0'),
        encoding="utf-8",
    )
    home_auto = tmp_path / "home_auto"
    drop_auto = tmp_path / "drop_auto"
    drop_auto.mkdir()
    rstore_auto = LocalRunStore(home_auto)
    wstore_auto = WatcherStore(home_auto)
    # Seed ref directly in store & mark 'deleting' in practice.db.
    from vektor.pipeline import ingest_run

    _write_minimal_openplanet(f_ref, run_id="sole_ref_deleting")
    ingest_run(rstore_auto, f_ref, is_reference=True, run_id="sole_ref_deleting")
    with sqlite3.connect(home_auto / "practice.db") as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("BEGIN IMMEDIATE")
        ensure_tombstones_schema(conn)
        ensure_lifecycle_guard_schema(conn)
        conn.execute(
            """
            INSERT INTO pending_deletes (
                run_id, tombstone_id, stage, force_delete, delete_source_file,
                source_paths_json, pre_delete_snapshot_json, created_at, updated_at
            ) VALUES (
                'sole_ref_deleting', 'td1', 'recorded', 0, 0,
                '[]', '{}', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'
            )
            """
        )
        conn.execute("COMMIT")

    _write_minimal_openplanet(drop_auto / "player_new.jsonl", run_id="player_new")
    wstore_auto.upsert_source(drop_auto, label="Auto", role="player", auto_analyze=True)
    svc_auto = TelemetryWatcherService(
        run_store=rstore_auto, watcher_store=wstore_auto, settle_seconds=0.01
    )
    svc_auto.run_once(wait_for_settle=True)
    rec_auto = wstore_auto.get_receipt(drop_auto / "player_new.jsonl")
    assert rec_auto is not None
    assert rec_auto.status == "ingested"
    assert rec_auto.analysis_status == "skipped_no_refs"
    assert isinstance(WatchedSourceRecord, type)


def test_delete_run_invalidates_terminal_verdicts_across_evidence_cases(tmp_path: Path) -> None:
    suite = generate_synthetic_suite()
    refs = suite["refs"]  # type: ignore[index]
    base_runs = suite["baseline_runs"]  # type: ignore[index]
    complied = suite["complied_runs"]  # type: ignore[index]
    not_exec_runs = suite["not_exec_runs"]  # type: ignore[index]

    # Case 1: Deleting ONLY follow-up run invalidates terminal verdict cleanly.
    s1 = LocalRunStore(tmp_path / "b3_sole")
    for r in [refs[0], base_runs[-1], complied[0]]:
        s1.save_run(r)
    _, h_list1 = analyze_run_against_references(
        s1, player_run_id=base_runs[-1].run_id, reference_run_ids=[refs[0].run_id]
    )
    h1_id = h_list1[0].hypothesis_id
    s1.transition_hypothesis_status(h1_id, HypothesisStatus.TESTING)
    v1 = verify_hypothesis_on_runs(
        s1, hypothesis_id=h1_id, followup_run_ids=[complied[0].run_id]
    )
    assert v1.status == HypothesisStatus.NOT_EXECUTED

    rep1 = s1.delete_run(complied[0].run_id)
    assert h1_id in rep1.invalidated_hypothesis_ids
    reloaded1 = s1.load_hypothesis(h1_id)
    assert reloaded1.status == HypothesisStatus.PROPOSED
    assert reloaded1.followup_run_ids == []
    assert reloaded1.evaluation_summary == {}
    assert (
        reloaded1.provenance.note is not None
        and f"verdict_invalidated:not_executed:deleted_run:{complied[0].run_id}"
        in reloaded1.provenance.note
    )
    with sqlite3.connect(s1.db_path) as conn:
        sql_status = conn.execute(
            "SELECT status FROM hypotheses WHERE hypothesis_id = ?", (h1_id,)
        ).fetchone()[0]
    assert sql_status == "proposed"
    _assert_vektor_referential_integrity(s1)

    # Case 2: Deleting 1 of 3 follow-up runs invalidates SUPPORTED and second terminal verdict.
    s2 = LocalRunStore(tmp_path / "b3_multi")
    for r in [refs[0], refs[1], *base_runs]:
        s2.save_run(r)
    _, h_list2 = analyze_run_against_references(
        s2,
        player_run_id=base_runs[-1].run_id,
        reference_run_ids=[refs[0].run_id, refs[1].run_id],
    )
    for r in [*complied, *not_exec_runs]:
        s2.save_run(r)
    h2_id = h_list2[0].hypothesis_id
    s2.transition_hypothesis_status(h2_id, HypothesisStatus.TESTING)
    v2 = verify_hypothesis_on_runs(
        s2, hypothesis_id=h2_id, followup_run_ids=[c.run_id for c in complied]
    )
    assert v2.status == HypothesisStatus.SUPPORTED

    # Second hypothesis evaluated against not_exec_runs -> non-SUPPORTED terminal verdict.
    h2b_id = f"{h2_id}_second"
    s2.save_hypothesis(
        s2.load_hypothesis(h2_id).model_copy(
            update={
                "hypothesis_id": h2b_id,
                "status": HypothesisStatus.TESTING,
                "followup_run_ids": [],
                "evaluation_summary": {},
            }
        )
    )
    v2b = verify_hypothesis_on_runs(
        s2, hypothesis_id=h2b_id, followup_run_ids=[r.run_id for r in not_exec_runs]
    )
    assert v2b.status in {
        HypothesisStatus.REFUTED,
        HypothesisStatus.INCONCLUSIVE,
        HypothesisStatus.NOT_EXECUTED,
    }

    rep2 = s2.delete_run(complied[0].run_id)
    assert h2_id in rep2.invalidated_hypothesis_ids
    reloaded2 = s2.load_hypothesis(h2_id)
    assert reloaded2.status == HypothesisStatus.PROPOSED
    assert reloaded2.followup_run_ids == []
    assert reloaded2.evaluation_summary == {}
    assert s2.load_hypothesis(h2b_id).status == v2b.status

    rep2b = s2.delete_run(not_exec_runs[0].run_id)
    assert h2b_id in rep2b.invalidated_hypothesis_ids
    assert s2.load_hypothesis(h2b_id).status == HypothesisStatus.PROPOSED
    assert s2.load_hypothesis(h2b_id).followup_run_ids == []
    assert s2.load_hypothesis(h2b_id).evaluation_summary == {}
    with sqlite3.connect(s2.db_path) as conn:
        assert (
            conn.execute(
                "SELECT status FROM hypotheses WHERE hypothesis_id = ?", (h2_id,)
            ).fetchone()[0]
            == "proposed"
        )
    _assert_vektor_referential_integrity(s2)

    # Case 3: Deleted run not in followup_run_ids, yet force=True prunes cited ref/snapshot.
    s3 = LocalRunStore(tmp_path / "b3_ref_pruned")
    for r in [refs[0], refs[1], *base_runs]:
        s3.save_run(r)
    _, h_list3 = analyze_run_against_references(
        s3,
        player_run_id=base_runs[-1].run_id,
        reference_run_ids=[refs[0].run_id, refs[1].run_id],
    )
    for r in complied:
        s3.save_run(r)
    h3_id = h_list3[0].hypothesis_id
    s3.transition_hypothesis_status(h3_id, HypothesisStatus.TESTING)
    v3 = verify_hypothesis_on_runs(
        s3, hypothesis_id=h3_id, followup_run_ids=[c.run_id for c in complied]
    )
    assert v3.status == HypothesisStatus.SUPPORTED
    assert refs[0].run_id not in v3.followup_run_ids

    rep3 = s3.delete_run(refs[0].run_id, force=True)
    assert h3_id in rep3.invalidated_hypothesis_ids
    reloaded3 = s3.load_hypothesis(h3_id)
    assert reloaded3.status == HypothesisStatus.PROPOSED
    assert reloaded3.followup_run_ids == []
    assert reloaded3.evaluation_summary == {}
    _assert_vektor_referential_integrity(s3)

    # Case 4: Overlap in BOTH baseline_run_ids & followup_run_ids (multi-baseline vs sole).
    s4 = LocalRunStore(tmp_path / "b3_overlap")
    for r in [refs[0], base_runs[0], base_runs[1], *complied]:
        s4.save_run(r)
    _, h_list4 = analyze_run_against_references(
        s4, player_run_id=base_runs[1].run_id, reference_run_ids=[refs[0].run_id]
    )
    h4 = h_list4[0]
    s4.transition_hypothesis_status(h4.hypothesis_id, HypothesisStatus.TESTING)
    # Include base_runs[0] as both history baseline AND one of followups!
    v4 = verify_hypothesis_on_runs(
        s4,
        hypothesis_id=h4.hypothesis_id,
        followup_run_ids=[base_runs[0].run_id, complied[0].run_id, complied[1].run_id],
    )
    assert base_runs[0].run_id in v4.baseline_run_ids
    assert base_runs[0].run_id in v4.followup_run_ids
    rep4 = s4.delete_run(base_runs[0].run_id)
    assert h4.hypothesis_id in rep4.invalidated_hypothesis_ids
    assert s4.load_hypothesis(h4.hypothesis_id).status == HypothesisStatus.PROPOSED
    assert s4.load_hypothesis(h4.hypothesis_id).followup_run_ids == []
    assert s4.load_hypothesis(h4.hypothesis_id).evaluation_summary == {}
    # Deleting primary attribution's target run still cascades hypothesis cleanly.
    rep4_target = s4.delete_run(base_runs[1].run_id)
    assert h4.hypothesis_id in rep4_target.cascaded_hypothesis_ids
    assert s4.list_hypotheses() == []


def test_delete_run_exact_snapshot_ownership_and_unknown_policy(tmp_path: Path) -> None:
    suite = generate_synthetic_suite()
    spec = suite["spec"]  # type: ignore[arg-type]
    base0 = suite["baseline_runs"][0]  # type: ignore[index]
    ref1, ref2 = suite["refs"][0], suite["refs"][1]  # type: ignore[index]

    r_abc = base0.model_copy(
        update={
            "run_id": "abc",
            "context": base0.context.model_copy(update={"is_reference": True}),
        }
    )
    r_abc_extra = simulate_synthetic_run(
        spec,
        run_id="abc_extra",
        player_id="p_extra",
        scenario="baseline_overbrake",
        seed=55,
        is_reference=False,
    )

    # Case 1: Overlapping IDs ('abc' vs 'abc_extra') with citation & uncited snapshots.
    s1 = LocalRunStore(tmp_path / "b4_overlap")
    s1.save_run(r_abc)
    s1.save_run(r_abc_extra)
    analyze_run_against_references(s1, player_run_id="abc_extra", reference_run_ids=["abc"])

    # Reference 'abc' cited in snap_abc_extra_<ck> MUST trigger ReferenceCitationError!
    with pytest.raises(ReferenceCitationError):
        s1.delete_run("abc", force=False)

    # Verify uncited snapshot belonging to 'abc_extra' is NOT deleted when uncited 'abc' deleted.
    s1_uncited = LocalRunStore(tmp_path / "b4_uncited")
    p_abc_plain = base0.model_copy(update={"run_id": "abc"})
    s1_uncited.save_run(ref1)
    s1_uncited.save_run(p_abc_plain)
    s1_uncited.save_run(r_abc_extra)
    analyze_run_against_references(s1_uncited, player_run_id="abc", reference_run_ids=[ref1.run_id])
    analyze_run_against_references(
        s1_uncited, player_run_id="abc_extra", reference_run_ids=[ref1.run_id]
    )
    comp_key = p_abc_plain.context.comparability_key()
    rep_abc = s1_uncited.delete_run("abc")
    assert f"snap_abc_{comp_key}" in rep_abc.deleted_snapshot_ids
    assert f"snap_abc_extra_{comp_key}" not in rep_abc.deleted_snapshot_ids
    loaded_extra, _ = s1_uncited.load_track_snapshot(f"snap_abc_extra_{comp_key}")
    assert loaded_extra.valid_lines

    # Case 2: Explicit owner_run_id=None ('unknown' ownership) & explicit owner mismatch.
    s2 = LocalRunStore(tmp_path / "b4_unknown")
    s2.save_run(ref1)
    s2.save_run(ref2)
    s2.save_run(r_abc)
    track = infer_track_geometry_from_runs([ref1, ref2])
    segs = partition_segments(track)

    # Unknown ownership snapshot carrying name snap_abc_<ck> AND citing 'abc' fails closed!
    s2.save_track_snapshot(
        f"snap_abc_{comp_key}",
        track,
        segs,
        ["abc", ref2.run_id],
        owner_run_id=None,
    )
    # Unknown ownership empty snapshot unrelated to 'abc' MUST stay untouched forever!
    empty_track = track.__class__(
        **{**track.__dict__, "valid_lines": ()},
    )
    s2.save_track_snapshot(
        "snap_unrelated_empty",
        empty_track,
        segs,
        [],
        owner_run_id=None,
    )
    with pytest.raises(ReferenceCitationError):
        s2.delete_run("abc", force=False)

    # force=True prunes 'abc' out of unknown-owner snapshot, preserving ref2 & snap_unrelated_empty.
    rep_u = s2.delete_run("abc", force=True)
    assert f"snap_abc_{comp_key}" in rep_u.updated_snapshot_ids
    assert "snap_unrelated_empty" not in rep_u.deleted_snapshot_ids
    with sqlite3.connect(s2.db_path) as conn:
        ids = {r[0] for r in conn.execute("SELECT snapshot_id FROM track_snapshots").fetchall()}
    assert {f"snap_abc_{comp_key}", "snap_unrelated_empty"} <= ids

    # Uncited unknown-owner snapshot even with name snap_<run_id>_<ck> is NOT orphan-deleted!
    uncited_unknown_run = simulate_synthetic_run(
        spec,
        run_id="uncited_u",
        player_id="p_u",
        scenario="baseline_overbrake",
        seed=88,
        is_reference=False,
    )
    s2.save_run(uncited_unknown_run)
    u_snap_id = f"snap_{uncited_unknown_run.run_id}_{comp_key}"
    s2.save_track_snapshot(u_snap_id, track, segs, [ref2.run_id], owner_run_id=None)
    rep_uncited_u = s2.delete_run(uncited_unknown_run.run_id)
    assert u_snap_id not in rep_uncited_u.deleted_snapshot_ids
    assert s2.load_track_snapshot(u_snap_id)[0].valid_lines

    # Explicit mismatched owner_run_id="other" on snap_p1_<ck> never falls back to ID parsing.
    s2.save_run(ref1)
    s2.save_track_snapshot(
        f"snap_{ref2.run_id}_{comp_key}",
        track,
        segs,
        [ref2.run_id],
        owner_run_id="other_run",
    )
    with pytest.raises(ReferenceCitationError):
        s2.delete_run(ref2.run_id, force=False)


def test_save_hypothesis_terminal_verdict_grant_provenance_and_nesting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Sealed one-shot issuer cannot be claimed again after module initialization.
    with pytest.raises(RuntimeError, match="already been claimed|Unauthorized"):
        store_mod._claim_verified_verdict_issuer()
    assert not hasattr(pipeline_mod, "_claim_verified_verdict_issuer")
    assert not hasattr(pipeline_mod, "_build_verify_hypothesis_fn")

    suite = generate_synthetic_suite()
    refs = suite["refs"]  # type: ignore[index]
    base_runs = suite["baseline_runs"]  # type: ignore[index]
    complied = suite["complied_runs"]  # type: ignore[index]

    store = LocalRunStore(tmp_path / "b5_store")
    for r in [*refs, *base_runs, *complied]:
        store.save_run(r)
    _, hyps = analyze_run_against_references(
        store,
        player_run_id=base_runs[-1].run_id,
        reference_run_ids=[r.run_id for r in refs],
    )
    # Seed a second independent hypothesis in TESTING for nested verification test.
    h1 = store.transition_hypothesis_status(hyps[0].hypothesis_id, HypothesisStatus.TESTING)
    h2 = h1.model_copy(
        update={
            "hypothesis_id": f"{h1.hypothesis_id}_nested_clone",
            "status": HypothesisStatus.TESTING,
        }
    )
    store.save_hypothesis(h2)
    follow_ids = [c.run_id for c in complied]

    # 1 & 2: Manually constructed terminal verdicts & forged evaluation_summary are rejected!
    forgetting_summary = {
        "baseline_runs": 4,
        "followup_valid_runs": 3,
        "followup_invalid_runs": 0,
        "adhered_runs": 3,
        "non_adhered_runs": 0,
        "baseline_median_ms": 1000.0,
        "observed_effect_ms": 200.0,
        "baseline_noise_95_ms": 40.0,
        "minimum_practical_effect_ms": 25.0,
        "required_threshold_ms": 40.0,
        "noise_source": "empirical_baseline_t95",
        "exit_speed_preserved": True,
        "adhered_exit_speed_kmh": 90.0,
        "baseline_exit_speed_kmh": 89.0,
        "primary_metric_key": "brake_overlap_ms",
        "adhered_metric_median": 0.0,
    }
    for terminal in (
        HypothesisStatus.SUPPORTED,
        HypothesisStatus.REFUTED,
        HypothesisStatus.INCONCLUSIVE,
        HypothesisStatus.NOT_EXECUTED,
    ):
        for summary in ({}, forgetting_summary):
            forged = h1.model_copy(
                update={
                    "status": terminal,
                    "followup_run_ids": follow_ids,
                    "evaluation_summary": summary,
                }
            )
            with pytest.raises(ValueError, match="cannot be persisted directly"):
                store.save_hypothesis(forged)
    assert store.load_hypothesis(h1.hypothesis_id).status == HypothesisStatus.TESTING

    # 3 & 4: Nested verification restores outer grant; second grant reuse inside post_save fails!
    reuse_errors: list[Exception] = []

    def _nested_pre(_s, live_h, _f) -> None:
        if live_h.hypothesis_id == h1.hypothesis_id:
            v_inner = verify_hypothesis_on_runs(
                store, hypothesis_id=h2.hypothesis_id, followup_run_ids=follow_ids
            )
            assert v_inner.status == HypothesisStatus.SUPPORTED

    def _reuse_post(_s, updated_h) -> None:
        if updated_h.hypothesis_id == h1.hypothesis_id:
            try:
                store.save_hypothesis(updated_h)
            except Exception as exc:
                reuse_errors.append(exc)

    verdict1 = verify_hypothesis_on_runs(
        store,
        hypothesis_id=h1.hypothesis_id,
        followup_run_ids=follow_ids,
        pre_save_hook=_nested_pre,
        post_save_hook=_reuse_post,
    )
    assert verdict1.status == HypothesisStatus.SUPPORTED
    assert store.load_hypothesis(h2.hypothesis_id).status == HypothesisStatus.SUPPORTED
    assert len(reuse_errors) == 1 and isinstance(reuse_errors[0], ValueError)
    assert store_mod._VERDICT_GRANT_STACK.get() == ()

    # 5: Failed write inside _write_tx() consumes grant, leaves no verdict, clears stack.
    h3 = h1.model_copy(
        update={
            "hypothesis_id": f"{h1.hypothesis_id}_fail_tx",
            "status": HypothesisStatus.TESTING,
        }
    )
    store.save_hypothesis(h3)
    captured_obj: list[CoachingHypothesis] = []
    orig_eval = pipeline_mod.evaluate_hypothesis

    def _capture_eval(hyp, b_o, f_o):
        res = orig_eval(hyp, b_o, f_o)
        captured_obj.append(res)
        return res

    monkeypatch.setattr(pipeline_mod, "evaluate_hypothesis", _capture_eval)
    orig_write_tx = store._write_tx

    def _failing_tx():
        raise sqlite3.OperationalError("simulated_tx_abort")

    store._write_tx = _failing_tx  # type: ignore[method-assign]
    with pytest.raises(sqlite3.OperationalError, match="simulated_tx_abort"):
        verify_hypothesis_on_runs(
            store, hypothesis_id=h3.hypothesis_id, followup_run_ids=follow_ids
        )
    store._write_tx = orig_write_tx  # type: ignore[method-assign]
    monkeypatch.setattr(pipeline_mod, "evaluate_hypothesis", orig_eval)

    assert store.load_hypothesis(h3.hypothesis_id).status == HypothesisStatus.TESTING
    assert store_mod._VERDICT_GRANT_STACK.get() == ()
    assert len(captured_obj) == 1
    with pytest.raises(ValueError, match="cannot be persisted directly"):
        store.save_hypothesis(captured_obj[0])


def test_direct_store_mutators_enforce_locks_and_deletion_fence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    suite = generate_synthetic_suite()
    refs = suite["refs"]  # type: ignore[index]
    base0, base1 = suite["baseline_runs"][0], suite["baseline_runs"][1]  # type: ignore[index]
    complied = suite["complied_runs"]  # type: ignore[index]

    home = tmp_path / "mutator_fences"
    store = LocalRunStore(home)
    with sqlite3.connect(home / "practice.db") as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("BEGIN IMMEDIATE")
        ensure_tombstones_schema(conn)
        ensure_lifecycle_guard_schema(conn)
        conn.execute("COMMIT")

    store.save_run(refs[0])
    store.save_run(base0)
    _, hyps = analyze_run_against_references(
        store, player_run_id=base0.run_id, reference_run_ids=[refs[0].run_id]
    )
    target_h = hyps[0]

    # Mark base1 as actively pending deletion before any store mutator is called.
    now = "2026-01-01T00:00:00+00:00"
    with sqlite3.connect(home / "practice.db") as conn:
        conn.execute(
            """
            INSERT INTO pending_deletes (
                run_id, tombstone_id, stage, force_delete, delete_source_file,
                source_paths_json, pre_delete_snapshot_json, created_at, updated_at
            ) VALUES (?, 'tm1', 'recorded', 0, 0, '[]', '{}', ?, ?)
            """,
            (base1.run_id, now, now),
        )
        conn.execute(
            """
            INSERT INTO run_curations (run_id, curation_status, reason, created_at, updated_at)
            VALUES (?, 'deleting', 'test', ?, ?)
            """,
            (base1.run_id, now, now),
        )

    # save_run() rejects deleting run BEFORE creating any .npz file!
    npz_before = set(store.obs_dir.glob("*.npz"))
    with pytest.raises(RunPendingDeletionError):
        store.save_run(base1)
    assert set(store.obs_dir.glob("*.npz")) == npz_before

    # save_attributions() rejects citing deleting run!
    attr_del = PerformanceAttribution(
        attribution_id="attr_deleting",
        target_run_id=base1.run_id,
        reference_run_ids=[refs[0].run_id],
        comparability_key=base0.context.comparability_key(),
        segment_id="seg_01",
        rank=1,
        support_label="most_supported_explanation",
        deficit_ms_low=10.0,
        deficit_ms_median=20.0,
        deficit_ms_high=30.0,
        onset_s_m=10.0,
        onset_offset_before_segment_m=5.0,
        primary_factor=AttributionFactor.BRAKING_PROFILE,
        sample_size_refs=1,
        explanation_summary="test",
        provenance=Provenance(
            source=DataSource.INFERRED, adapter_id="a", adapter_version="1", confidence=0.8
        ),
    )
    with pytest.raises(RunPendingDeletionError):
        store.save_attributions([attr_del])

    # save_track_snapshot() rejects citing deleting run (owner or reference)!
    track = infer_track_geometry_from_runs([refs[0]])
    segs = partition_segments(track)
    with pytest.raises(RunPendingDeletionError):
        store.save_track_snapshot(
            "snap_blocked", track, segs, [refs[0].run_id], owner_run_id=base1.run_id
        )

    # save_hypothesis() & transition_hypothesis_status(..., TESTING) reject deleting runs!
    blocked_h = CoachingHypothesis(
        hypothesis_id="h_blocked",
        comparability_key=base0.context.comparability_key(),
        segment_id="seg_01",
        attribution_id=target_h.attribution_id,
        statement="test",
        expected_gain_ms_low=5.0,
        expected_gain_ms_high=10.0,
        target_predicates=[
            BehaviorPredicate(
                metric_key="brake_overlap_ms",
                operator="le",
                target_low=10.0,
                baseline_value=50.0,
                unit="ms",
            )
        ],
        recommended_drill="drill",
        status=HypothesisStatus.PROPOSED,
        baseline_run_ids=[base1.run_id],
        provenance=Provenance(
            source=DataSource.INFERRED, adapter_id="a", adapter_version="1", confidence=0.8
        ),
    )
    with pytest.raises(RunPendingDeletionError):
        store.save_hypothesis(blocked_h)

    # set_run_reference() rejects deleting run!
    with pytest.raises(RunPendingDeletionError):
        store.set_run_reference(base1.run_id, True)

    # Clear base1 deleting state and save a TESTING hypothesis citing base1 for transition test.
    with sqlite3.connect(home / "practice.db") as conn:
        conn.execute("DELETE FROM pending_deletes WHERE run_id = ?", (base1.run_id,))
        conn.execute("DELETE FROM run_curations WHERE run_id = ?", (base1.run_id,))
    store.save_run(base1)
    store.save_hypothesis(blocked_h)
    with sqlite3.connect(home / "practice.db") as conn:
        conn.execute(
            """
            INSERT INTO pending_deletes (
                run_id, tombstone_id, stage, force_delete, delete_source_file,
                source_paths_json, pre_delete_snapshot_json, created_at, updated_at
            ) VALUES (?, 'tm2', 'recorded', 0, 0, '[]', '{}', ?, ?)
            """,
            (base1.run_id, now, now),
        )
    with pytest.raises(RunPendingDeletionError):
        store.transition_hypothesis_status("h_blocked", HypothesisStatus.TESTING)

    # Direct concurrent transition_hypothesis_status() & delete_run() serialize vs verification!
    with sqlite3.connect(home / "practice.db") as conn:
        conn.execute("DELETE FROM pending_deletes")
    for c in complied:
        store.save_run(c)
    follow_ids = [c.run_id for c in complied]
    store.transition_hypothesis_status(target_h.hypothesis_id, HypothesisStatus.TESTING)

    entered_eval = threading.Event()
    release_eval = threading.Event()
    orig_eval = pipeline_mod.evaluate_hypothesis

    def _paused(hyp, b_o, f_o):
        entered_eval.set()
        assert release_eval.wait(timeout=5)
        return orig_eval(hyp, b_o, f_o)

    monkeypatch.setattr(pipeline_mod, "evaluate_hypothesis", _paused)
    errs: list[Exception] = []

    def _run_v() -> None:
        try:
            verify_hypothesis_on_runs(
                store, hypothesis_id=target_h.hypothesis_id, followup_run_ids=follow_ids
            )
        except Exception as exc:
            errs.append(exc)

    tv = threading.Thread(target=_run_v)
    tv.start()
    assert entered_eval.wait(timeout=5)
    # Direct transition_hypothesis_status WITHOUT manual lock aborts stale verification!
    store.transition_hypothesis_status(target_h.hypothesis_id, HypothesisStatus.PROPOSED)
    release_eval.set()
    tv.join(timeout=5)
    monkeypatch.setattr(pipeline_mod, "evaluate_hypothesis", orig_eval)
    assert len(errs) == 1
    assert store.load_hypothesis(target_h.hypothesis_id).status == HypothesisStatus.PROPOSED

    # Direct delete_run WITHOUT manual lock serializes and cleanly aborts paused verification!
    store.transition_hypothesis_status(target_h.hypothesis_id, HypothesisStatus.TESTING)
    entered_eval.clear()
    release_eval.clear()
    errs.clear()
    monkeypatch.setattr(pipeline_mod, "evaluate_hypothesis", _paused)
    tv2 = threading.Thread(target=_run_v)
    tv2.start()
    assert entered_eval.wait(timeout=5)
    store.delete_run(complied[0].run_id)
    release_eval.set()
    tv2.join(timeout=5)
    monkeypatch.setattr(pipeline_mod, "evaluate_hypothesis", orig_eval)
    assert len(errs) == 1
    assert store.load_hypothesis(target_h.hypothesis_id).status == HypothesisStatus.TESTING
