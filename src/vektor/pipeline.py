"""End-to-end vektor M1 pipeline coordinating adapters, alignment, and verification."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager, closing
from pathlib import Path
from typing import Any

from vektor.adapters.trackmania.adapter import TrackmaniaAdapter
from vektor.alignment.segments import TrackSegment, compute_segment_outcomes, partition_segments
from vektor.alignment.spatial import AlignedTrajectory, align_run_to_track
from vektor.alignment.track_geometry import TrackGeometry, infer_track_geometry_from_runs
from vektor.attribution.engine import attribute_performance_gaps
from vektor.coaching.composer import CoachingReport, compose_coaching_report
from vektor.core.adapter import AdapterRegistry
from vektor.core.schema import CanonicalRun, CoachingHypothesis, SegmentOutcome
from vektor.hypothesis.loop import evaluate_hypothesis, generate_hypotheses
from vektor.practice.fingerprint import (
    DeletedRunTombstoneError,
    compute_canonical_telemetry_sha256,
    compute_file_raw_sha256,
)
from vektor.practice.tombstones import (
    RunLifecycleEligibilityError,
    RunPendingDeletionError,
    assert_runs_not_deleting,
    check_ingestion_tombstone,
    lifecycle_operation_lock,
    list_excluded_run_ids,
    list_pending_delete_run_ids,
)
from vektor.storage.store import LocalRunStore, _claim_verified_verdict_issuer

__all__ = [
    "RunExcludedError",
    "RunLifecycleEligibilityError",
    "RunPendingDeletionError",
    "analyze_run_against_references",
    "default_registry",
    "ingest_run",
    "verify_hypothesis_on_runs",
]


class RunExcludedError(Exception):
    """Raised when an operation explicitly targets or relies on a soft-excluded run."""

    def __init__(self, run_id: str, message: str | None = None) -> None:
        self.run_id = run_id
        super().__init__(message or f"Run '{run_id}' is excluded from analysis")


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
    telemetry_sha = compute_canonical_telemetry_sha256(run)
    with lifecycle_operation_lock(store.base_dir):
        tombstone = check_ingestion_tombstone(
            store.base_dir,
            run,
            path,
            precomputed_telemetry_sha256=telemetry_sha,
        )
        if tombstone is not None:
            raise DeletedRunTombstoneError(
                tombstone_id=tombstone.tombstone_id,
                run_id=tombstone.run_id,
                comparability_key=tombstone.comparability_key,
                matched_by=tombstone.matched_by,
                reason=tombstone.reason,
            )
        assert_runs_not_deleting(store.base_dir, [run.run_id])
        store.save_run(run)
        return store.load_run(run.run_id)


def _practice_db_initialized(base_dir: Path) -> bool:
    return (Path(base_dir).expanduser() / "practice.db").is_file()


def _run_input_digest(store: LocalRunStore, run_id: str) -> str:
    """Compute a deterministic digest of persisted SQLite run metadata and raw NPZ bytes."""
    with closing(sqlite3.connect(store.db_path, timeout=15.0)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            """
            SELECT comparability_key, is_reference, total_time_ms, valid_run,
                   context_json, events_json, decisions_json, outcome_json,
                   obs_meta_json, obs_npz_path
            FROM runs WHERE run_id = ?
            """,
            (run_id,),
        ).fetchone()
    if row is None:
        raise RunLifecycleEligibilityError(
            "RUN_NOT_FOUND",
            [run_id],
            f"Run '{run_id}' disappeared before pre-commit validation",
        )
    npz_path = Path(str(row["obs_npz_path"]))
    if not npz_path.is_file():
        raise RunLifecycleEligibilityError(
            "RUN_NOT_FOUND",
            [run_id],
            f"Run '{run_id}' observation frames disappeared before pre-commit validation",
        )
    npz_sha = compute_file_raw_sha256(npz_path)
    payload = {
        "run_id": run_id,
        "comparability_key": str(row["comparability_key"]),
        "is_reference": int(row["is_reference"]),
        "total_time_ms": float(row["total_time_ms"]),
        "valid_run": int(row["valid_run"]),
        "context_json": str(row["context_json"]),
        "events_json": str(row["events_json"]),
        "decisions_json": str(row["decisions_json"]),
        "outcome_json": str(row["outcome_json"]),
        "obs_meta_json": str(row["obs_meta_json"]),
        "npz_sha256": npz_sha,
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _snapshot_and_attr_citation_ids(
    store: LocalRunStore, hyp: CoachingHypothesis
) -> tuple[str | None, str | None, list[str]]:
    """Return live attribution digest, snapshot digest, and cited reference run IDs."""
    cited: list[str] = []
    attr_digest: str | None = None
    snap_digest: str | None = None
    with closing(sqlite3.connect(store.db_path, timeout=15.0)) as conn:
        conn.row_factory = sqlite3.Row
        arow = conn.execute(
            "SELECT payload_json FROM attributions WHERE attribution_id = ?",
            (hyp.attribution_id,),
        ).fetchone()
        if arow is not None:
            raw_attr = str(arow["payload_json"])
            attr_digest = hashlib.sha256(raw_attr.encode("utf-8")).hexdigest()
            attr_refs = json.loads(raw_attr).get("reference_run_ids", [])
            cited.extend(str(r) for r in attr_refs)
        if hyp.track_snapshot_id is not None:
            srow = conn.execute(
                "SELECT reference_run_ids_json, payload_json "
                "FROM track_snapshots WHERE snapshot_id = ?",
                (hyp.track_snapshot_id,),
            ).fetchone()
            if srow is not None:
                raw_refs = str(srow["reference_run_ids_json"])
                raw_payload = str(srow["payload_json"])
                snap_digest = hashlib.sha256(
                    (raw_refs + "\n" + raw_payload).encode("utf-8")
                ).hexdigest()
                cited.extend(str(r) for r in json.loads(raw_refs))
    return attr_digest, snap_digest, list(dict.fromkeys(cited))


def _hypothesis_verification_basis(
    store: LocalRunStore,
    hyp: CoachingHypothesis,
    *,
    effective_followup_run_ids: tuple[str, ...],
    used_track_snapshot: bool,
    fallback_ref_ids: tuple[str, ...] | None,
) -> dict[str, Any]:
    """Capture complete evaluation-affecting basis across hypothesis, backing rows, and runs."""
    attr_digest, snap_digest, _ = _snapshot_and_attr_citation_ids(store, hyp)
    if hyp.track_snapshot_id is not None and used_track_snapshot and snap_digest is None:
        raise RunLifecycleEligibilityError(
            "HYPOTHESIS_STATE_CHANGED",
            [hyp.hypothesis_id],
            f"Track snapshot '{hyp.track_snapshot_id}' disappeared before verification commit",
        )
    fallback_digests: tuple[tuple[str, str], ...] | None = None
    if fallback_ref_ids is not None:
        fallback_digests = tuple((rid, _run_input_digest(store, rid)) for rid in fallback_ref_ids)
    return {
        "hypothesis_id": hyp.hypothesis_id,
        "comparability_key": hyp.comparability_key,
        "segment_id": hyp.segment_id,
        "attribution_id": hyp.attribution_id,
        "attribution_digest": attr_digest,
        "expected_gain_ms_low": float(hyp.expected_gain_ms_low),
        "expected_gain_ms_high": float(hyp.expected_gain_ms_high),
        "target_predicates": tuple(p.model_dump() for p in hyp.target_predicates),
        "status": hyp.status.value,
        "baseline_run_ids": tuple(hyp.baseline_run_ids),
        "stored_followup_run_ids": tuple(hyp.followup_run_ids),
        "effective_followup_run_ids": tuple(effective_followup_run_ids),
        "track_snapshot_id": hyp.track_snapshot_id,
        "track_snapshot_digest": snap_digest if used_track_snapshot else None,
        "fallback_ref_digests": fallback_digests,
        "baseline_run_digests": tuple(
            (rid, _run_input_digest(store, rid)) for rid in hyp.baseline_run_ids
        ),
        "followup_run_digests": tuple(
            (rid, _run_input_digest(store, rid)) for rid in effective_followup_run_ids
        ),
    }


def analyze_run_against_references(
    store: LocalRunStore,
    *,
    player_run_id: str,
    reference_run_ids: list[str] | None = None,
    track_geometry: TrackGeometry | None = None,
    registry: AdapterRegistry | None = None,
    excluded_run_ids: set[str] | None = None,
) -> tuple[CoachingReport, list[CoachingHypothesis]]:
    """Run full 5-layer spatial alignment, attribution ranking, and hypothesis generation."""
    reg = registry or default_registry()
    practice_exists = _practice_db_initialized(store.base_dir)
    explicit_ids = [player_run_id, *(reference_run_ids or [])]
    assert_runs_not_deleting(store.base_dir, explicit_ids)

    effective_excluded = (excluded_run_ids or set()) | list_excluded_run_ids(store.base_dir)
    if player_run_id in effective_excluded:
        raise RunExcludedError(player_run_id, f"Run '{player_run_id}' is excluded from analysis")
    if reference_run_ids:
        for rid in reference_run_ids:
            if rid in effective_excluded:
                raise RunExcludedError(rid, f"Reference run '{rid}' is excluded from analysis")

    player_run = store.load_run(player_run_id)
    initial_player_is_ref = player_run.context.is_reference
    comp_key = player_run.context.comparability_key()
    deleting_ids = list_pending_delete_run_ids(store.base_dir)

    if reference_run_ids:
        ref_runs = [store.load_run(rid) for rid in reference_run_ids]
        for ref in ref_runs:
            if practice_exists and not ref.context.is_reference:
                raise RunLifecycleEligibilityError(
                    "REFERENCE_ELIGIBILITY_CHANGED",
                    [ref.run_id],
                    f"Run '{ref.run_id}' is not an eligible reference run",
                )
    else:
        raw_refs = store.list_runs(comparability_key=comp_key, is_reference=True)
        ref_runs = [
            r
            for r in raw_refs
            if r.run_id not in deleting_ids and r.run_id not in effective_excluded
        ]
    if not ref_runs:
        raise ValueError(f"No comparable reference runs found for comparability_key={comp_key}")

    for ref in ref_runs:
        if ref.context.comparability_key() != comp_key:
            raise ValueError(
                f"Reference run {ref.run_id} is not comparable to player run {player_run.run_id}"
            )

    initial_ref_is_ref = {r.run_id: r.context.is_reference for r in ref_runs}
    player_digest = _run_input_digest(store, player_run.run_id)
    ref_digests = {r.run_id: _run_input_digest(store, r.run_id) for r in ref_runs}

    # Snapshot prior player runs + digests together with player/ref inputs before heavy compute.
    all_player_runs = store.list_runs(
        comparability_key=comp_key, is_reference=False, player_id=player_run.player_id
    )
    history_runs = [
        hr
        for hr in all_player_runs
        if (
            hr.run_id != player_run.run_id
            and hr.run_id not in deleting_ids
            and hr.run_id not in effective_excluded
        )
    ]
    history_digests = {hr.run_id: _run_input_digest(store, hr.run_id) for hr in history_runs}

    # Precompute track geometry and alignment outside locks.
    track = track_geometry or infer_track_geometry_from_runs(ref_runs)
    segments: list[TrackSegment] = partition_segments(track)
    snapshot_id = f"snap_{player_run.run_id}_{comp_key}"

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

    history_pairs: list[tuple[CanonicalRun, AlignedTrajectory]] = [
        (hr, align_run_to_track(hr, track)) for hr in history_runs
    ]

    attributions = attribute_performance_gaps(
        player_run=enriched_player,
        player_aligned=player_aligned,
        track=track,
        ref_runs=ref_runs,
        ref_aligned_list=ref_aligned,
        segments=segments,
        player_history_runs=history_pairs,
    )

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

    involved_ids = [
        player_run.run_id,
        *(r.run_id for r in ref_runs),
        *(hr.run_id for hr, _ in history_pairs),
    ]
    with lifecycle_operation_lock(store.base_dir):
        assert_runs_not_deleting(store.base_dir, involved_ids)
        live_excluded = (excluded_run_ids or set()) | list_excluded_run_ids(store.base_dir)
        live_practice = _practice_db_initialized(store.base_dir)

        if player_run.run_id in live_excluded:
            raise RunExcludedError(
                player_run.run_id, f"Run '{player_run.run_id}' was excluded during analysis"
            )
        try:
            live_player = store.load_run(player_run.run_id)
        except KeyError as exc:
            raise RunLifecycleEligibilityError(
                "RUN_NOT_FOUND",
                [player_run.run_id],
                f"Run '{player_run.run_id}' disappeared before analysis commit",
            ) from exc
        if (
            live_player.context.is_reference != initial_player_is_ref
            or _run_input_digest(store, player_run.run_id) != player_digest
        ):
            raise RunLifecycleEligibilityError(
                "RUN_ELIGIBILITY_CHANGED",
                [player_run.run_id],
                f"Run '{player_run.run_id}' changed lifecycle state or content during analysis",
            )

        for ref in ref_runs:
            if ref.run_id in live_excluded:
                raise RunExcludedError(
                    ref.run_id, f"Reference run '{ref.run_id}' was excluded during analysis"
                )
            try:
                live_ref = store.load_run(ref.run_id)
            except KeyError as exc:
                raise RunLifecycleEligibilityError(
                    "RUN_NOT_FOUND",
                    [ref.run_id],
                    f"Reference run '{ref.run_id}' disappeared before analysis commit",
                ) from exc
            ref_demoted = not live_ref.context.is_reference
            if (initial_ref_is_ref[ref.run_id] or live_practice) and ref_demoted:
                raise RunLifecycleEligibilityError(
                    "REFERENCE_ELIGIBILITY_CHANGED",
                    [ref.run_id],
                    f"Reference run '{ref.run_id}' was demoted during analysis",
                )
            if _run_input_digest(store, ref.run_id) != ref_digests[ref.run_id]:
                raise RunLifecycleEligibilityError(
                    "REFERENCE_ELIGIBILITY_CHANGED",
                    [ref.run_id],
                    f"Reference run '{ref.run_id}' content changed during analysis",
                )

        for hr, _ in history_pairs:
            if hr.run_id in live_excluded:
                raise RunLifecycleEligibilityError(
                    "BASELINE_ELIGIBILITY_CHANGED",
                    [hr.run_id],
                    f"History baseline run '{hr.run_id}' was excluded during analysis",
                )
            try:
                live_hr = store.load_run(hr.run_id)
            except KeyError as exc:
                raise RunLifecycleEligibilityError(
                    "BASELINE_ELIGIBILITY_CHANGED",
                    [hr.run_id],
                    f"History baseline run '{hr.run_id}' disappeared during analysis",
                ) from exc
            if (
                live_hr.context.is_reference
                or _run_input_digest(store, hr.run_id) != history_digests[hr.run_id]
            ):
                raise RunLifecycleEligibilityError(
                    "BASELINE_ELIGIBILITY_CHANGED",
                    [hr.run_id],
                    f"History baseline run '{hr.run_id}' changed eligibility or content",
                )

        store.save_track_snapshot(
            snapshot_id,
            track,
            segments,
            [r.run_id for r in ref_runs],
            owner_run_id=player_run.run_id,
        )
        store.save_run(enriched_player, analysis_update=True)
        store.save_attributions(attributions)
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


def _build_verify_hypothesis_fn(
    grant_scope: Callable[[LocalRunStore, CoachingHypothesis], AbstractContextManager[None]],
) -> Callable[..., CoachingHypothesis]:
    def verify_hypothesis_on_runs(
        store: LocalRunStore,
        *,
        hypothesis_id: str,
        followup_run_ids: list[str],
        track_geometry: TrackGeometry | None = None,
        require_active_followups: bool = False,
        pre_save_hook: (
            Callable[[LocalRunStore, CoachingHypothesis, list[CanonicalRun]], None] | None
        ) = None,
        post_save_hook: Callable[[LocalRunStore, CoachingHypothesis], None] | None = None,
    ) -> CoachingHypothesis:
        """Align follow-up runs and empirically test behavioral adherence + segment gain."""
        from vektor.storage.comparability import assert_comparability_ready

        assert_comparability_ready(store.base_dir)
        hyp = store.load_hypothesis(hypothesis_id)
        comp_key = hyp.comparability_key
        _, _, cited_ref_ids = _snapshot_and_attr_citation_ids(store, hyp)
        practice_exists = _practice_db_initialized(store.base_dir)

        assert_runs_not_deleting(
            store.base_dir, [*followup_run_ids, *hyp.baseline_run_ids, *cited_ref_ids]
        )
        entry_excluded = list_excluded_run_ids(store.base_dir)
        if require_active_followups or practice_exists:
            for fid in followup_run_ids:
                if fid in entry_excluded:
                    raise RunExcludedError(
                        fid, f"Follow-up run '{fid}' is excluded from verification"
                    )

        used_snapshot = False
        fallback_ref_ids: tuple[str, ...] | None = None
        if track_geometry is not None:
            track = track_geometry
            segments = partition_segments(track)
        elif hyp.track_snapshot_id is not None:
            track, segments = store.load_track_snapshot(hyp.track_snapshot_id)
            used_snapshot = True
        else:
            deleting_ids = list_pending_delete_run_ids(store.base_dir)
            raw_refs = store.list_runs(comparability_key=comp_key, is_reference=True)
            ref_runs = [
                r
                for r in raw_refs
                if r.run_id not in deleting_ids and r.run_id not in entry_excluded
            ]
            if not ref_runs:
                raise ValueError(
                    f"No comparable reference runs found for hypothesis {hypothesis_id}"
                )
            fallback_ref_ids = tuple(r.run_id for r in ref_runs)
            track = infer_track_geometry_from_runs(ref_runs)
            segments = partition_segments(track)

        if require_active_followups:
            for fid in followup_run_ids:
                f_run = store.load_run(fid)
                if f_run.context.is_reference:
                    raise RunLifecycleEligibilityError(
                        "CANDIDATE_PROMOTED_TO_REFERENCE",
                        [fid],
                        f"Follow-up run '{fid}' is marked as a reference run",
                    )

        initial_basis = _hypothesis_verification_basis(
            store,
            hyp,
            effective_followup_run_ids=tuple(followup_run_ids),
            used_track_snapshot=used_snapshot,
            fallback_ref_ids=fallback_ref_ids,
        )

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

        with lifecycle_operation_lock(store.base_dir):
            _, _, live_cited_refs = _snapshot_and_attr_citation_ids(store, hyp)
            assert_runs_not_deleting(
                store.base_dir,
                [*followup_run_ids, *hyp.baseline_run_ids, *cited_ref_ids, *live_cited_refs],
            )
            try:
                live_hyp = store.load_hypothesis(hypothesis_id)
            except KeyError as exc:
                raise RunLifecycleEligibilityError(
                    "HYPOTHESIS_STATE_CHANGED",
                    [hypothesis_id],
                    f"Hypothesis '{hypothesis_id}' disappeared before verification commit",
                ) from exc

            live_excluded = list_excluded_run_ids(store.base_dir)
            live_practice = _practice_db_initialized(store.base_dir)
            live_deleting = list_pending_delete_run_ids(store.base_dir)

            live_fallback_ids: tuple[str, ...] | None = None
            if fallback_ref_ids is not None:
                raw_live_refs = store.list_runs(comparability_key=comp_key, is_reference=True)
                live_fallback = [
                    r
                    for r in raw_live_refs
                    if r.run_id not in live_deleting and r.run_id not in live_excluded
                ]
                live_fallback_ids = tuple(r.run_id for r in live_fallback)

            live_basis = _hypothesis_verification_basis(
                store,
                live_hyp,
                effective_followup_run_ids=tuple(followup_run_ids),
                used_track_snapshot=used_snapshot,
                fallback_ref_ids=live_fallback_ids,
            )
            if live_basis != initial_basis:
                raise RunLifecycleEligibilityError(
                    "HYPOTHESIS_STATE_CHANGED",
                    [hypothesis_id],
                    f"Hypothesis '{hypothesis_id}' verification inputs changed during evaluation",
                )

            for bid in live_hyp.baseline_run_ids:
                if bid in live_excluded:
                    raise RunExcludedError(
                        bid, f"Baseline run '{bid}' was excluded during verification"
                    )

            live_followups: list[CanonicalRun] = []
            for fid in followup_run_ids:
                if fid in live_excluded:
                    raise RunExcludedError(
                        fid, f"Follow-up run '{fid}' was excluded during verification"
                    )
                try:
                    live_f = store.load_run(fid)
                except KeyError as exc:
                    raise RunLifecycleEligibilityError(
                        "RUN_NOT_FOUND",
                        [fid],
                        f"Follow-up run '{fid}' disappeared before verification commit",
                    ) from exc
                if (require_active_followups or live_practice) and live_f.context.is_reference:
                    raise RunLifecycleEligibilityError(
                        "CANDIDATE_PROMOTED_TO_REFERENCE",
                        [fid],
                        f"Follow-up run '{fid}' was promoted to reference during verification",
                    )
                live_followups.append(live_f)

            if pre_save_hook is not None:
                pre_save_hook(store, live_hyp, live_followups)

            with grant_scope(store, updated):
                store.save_hypothesis(updated)

            if post_save_hook is not None:
                post_save_hook(store, updated)

        return updated

    return verify_hypothesis_on_runs


verify_hypothesis_on_runs = _build_verify_hypothesis_fn(_claim_verified_verdict_issuer())
del _build_verify_hypothesis_fn, _claim_verified_verdict_issuer
