"""Read-only projection seam exposing frozen M1 alignment, outcomes, and reports to the UI."""

from __future__ import annotations

import contextlib
import sqlite3
import threading
from collections import OrderedDict
from typing import Any

import numpy as np

from vektor.adapters.trackmania.map_names import local_map_names
from vektor.alignment.segments import TrackSegment, compute_segment_outcomes, partition_segments
from vektor.alignment.spatial import AlignedTrajectory, align_run_to_track
from vektor.alignment.track_geometry import TrackGeometry, infer_track_geometry_from_runs
from vektor.coaching.composer import CoachingReport, compose_coaching_report
from vektor.core.schema import CanonicalRun, CoachingHypothesis, SegmentOutcome
from vektor.practice.tombstones import (
    lifecycle_operation_lock,
    list_excluded_run_ids,
    list_pending_delete_run_ids,
)
from vektor.storage.comparability import assert_comparability_ready
from vektor.storage.store import LocalRunStore
from vektor.web.dtos import (
    AlignedSeriesDTO,
    ComparabilityGroupDTO,
    HypothesisViewDTO,
    ReferenceLineDTO,
    RunCurationStatus,
    RunDetailDTO,
    RunListResponseDTO,
    RunProjectionDTO,
    RunSummaryDTO,
    TrackCorridorDTO,
    WeaknessItemDTO,
    WeaknessSummaryDTO,
)


def _stride_indices(length: int, step: int) -> np.ndarray:
    """Return evenly spaced indices along s_grid while preserving start and end samples."""
    if length <= 1 or step <= 1:
        return np.arange(length, dtype=int)
    idx = np.arange(0, length, step, dtype=int)
    if idx[-1] != length - 1:
        idx = np.append(idx, length - 1)
    return idx


def _xz_pairs(points: np.ndarray, idx: np.ndarray) -> list[tuple[float, float]]:
    return [(float(points[i, 0]), float(points[i, 2])) for i in idx]


def _float_series(values: np.ndarray, idx: np.ndarray) -> list[float]:
    return [float(values[i]) for i in idx]


class ProjectionService:
    """Read-only projection builder delegating 100% of math to frozen M1 functions."""

    def __init__(self, store: LocalRunStore, *, cache_size: int = 32) -> None:
        self.store = store
        self._map_names = local_map_names()
        self._cache_size = max(1, cache_size)
        self._cache: OrderedDict[
            tuple[Any, ...],
            tuple[TrackGeometry, list[TrackSegment], AlignedTrajectory, list[SegmentOutcome]],
        ] = OrderedDict()
        self._db_lock = threading.Lock()
        self._observer_conn: sqlite3.Connection | None = None
        self._last_data_version: int | None = None

    def invalidate(self) -> None:
        """Clear cached alignment projections after new runs or analyses land in store."""
        with self._db_lock:
            self._cache.clear()

    def close(self) -> None:
        """Close the persistent read-only SQLite observer connection."""
        with self._db_lock:
            if self._observer_conn is not None:
                try:
                    self._observer_conn.close()
                finally:
                    self._observer_conn = None
                    self._last_data_version = None

    def _sync_external_db_changes(self) -> None:
        """Invalidate in-memory cache if another process committed to vektor.db."""
        db_path = self.store.db_path
        if not db_path.exists():
            return
        with self._db_lock:
            try:
                if self._observer_conn is None:
                    uri = f"{db_path.resolve().as_uri()}?mode=ro"
                    self._observer_conn = sqlite3.connect(
                        uri, uri=True, timeout=5.0, check_same_thread=False
                    )
                    row = self._observer_conn.execute("PRAGMA data_version").fetchone()
                    self._last_data_version = int(row[0]) if row is not None else 0
                    return
                row = self._observer_conn.execute("PRAGMA data_version").fetchone()
                cur_ver = int(row[0]) if row is not None else 0
                if self._last_data_version is not None and cur_ver != self._last_data_version:
                    self._cache.clear()
                self._last_data_version = cur_ver
            except sqlite3.Error:
                if self._observer_conn is not None:
                    with contextlib.suppress(sqlite3.Error):
                        self._observer_conn.close()
                    self._observer_conn = None
                    self._last_data_version = None

    def _curations(self) -> dict[str, RunCurationStatus]:
        statuses: dict[str, RunCurationStatus] = dict.fromkeys(
            list_excluded_run_ids(self.store.base_dir), "excluded"
        )
        statuses.update(dict.fromkeys(list_pending_delete_run_ids(self.store.base_dir), "deleting"))
        return statuses

    def summarize_run(
        self,
        run: CanonicalRun,
        *,
        has_attributions: bool | None = None,
        curations: dict[str, RunCurationStatus] | None = None,
    ) -> RunSummaryDTO:
        has_attr = (
            has_attributions
            if has_attributions is not None
            else bool(self.store.list_attributions(run.run_id))
        )
        return RunSummaryDTO(
            run_id=run.run_id,
            player_id=run.player_id,
            created_at=run.created_at,
            comparability_key=run.context.comparability_key(),
            game=run.context.game,
            map_or_seed=run.context.map_or_seed,
            map_name=self._map_names.resolve(run.context.map_or_seed, run.context.map_name)
            if run.context.game in {"trackmania", "trackmania_2020"}
            else run.context.map_name,
            ruleset=run.context.ruleset,
            patch=run.context.patch,
            is_reference=run.context.is_reference,
            total_time_ms=run.outcome.total_time_ms,
            valid_run=run.outcome.valid_run,
            completed=run.outcome.completed,
            respawn_count=run.outcome.respawn_count,
            curation_status=(self._curations() if curations is None else curations).get(
                run.run_id, "active"
            ),
            inferred_wall_impact_count=sum(
                event.event_type == "wall_impact"
                and event.provenance.source in {"derived", "inferred"}
                for event in run.events
            ),
            observation_count=len(run.observations),
            event_count=len(run.events),
            decision_count=len(run.decisions),
            has_attributions=has_attr,
            public_policy=run.context.public_policy,
        )

    def list_runs_grouped(
        self,
        *,
        comparability_key: str | None = None,
        is_reference: bool | None = None,
        player_id: str | None = None,
    ) -> RunListResponseDTO:
        self._sync_external_db_changes()
        runs = self.store.list_runs(
            comparability_key=comparability_key,
            is_reference=is_reference,
            player_id=player_id,
        )
        curations = self._curations()
        summaries = [self.summarize_run(r, curations=curations) for r in runs]
        groups_map: dict[str, dict[str, Any]] = {}
        for r, summary in zip(runs, summaries, strict=True):
            ck = r.context.comparability_key()
            grp = groups_map.setdefault(
                ck,
                {
                    "comparability_key": ck,
                    "game": r.context.game,
                    "map_or_seed": r.context.map_or_seed,
                    "map_name": summary.map_name,
                    "ruleset": r.context.ruleset,
                    "patch": r.context.patch,
                    "player_run_count": 0,
                    "reference_run_count": 0,
                },
            )
            if not grp["map_name"] and summary.map_name:
                grp["map_name"] = summary.map_name
            if r.context.is_reference:
                grp["reference_run_count"] += 1
            else:
                grp["player_run_count"] += 1
        groups = [ComparabilityGroupDTO(**g) for g in groups_map.values()]
        return RunListResponseDTO(runs=summaries, comparability_groups=groups)

    def get_run_detail(self, run_id: str) -> RunDetailDTO:
        self._sync_external_db_changes()
        run = self.store.load_run(run_id)
        return RunDetailDTO(
            run=self.summarize_run(run),
            context=run.context,
            events=run.events,
            decisions=run.decisions,
            outcome=run.outcome,
        )

    def _resolve_track_and_segments(
        self,
        player_run: CanonicalRun,
        ref_runs: list[CanonicalRun],
        *,
        explicit_refs: bool,
    ) -> tuple[TrackGeometry, list[TrackSegment], str] | None:
        comp_key = player_run.context.comparability_key()
        eligible_ids = {ref.run_id for ref in ref_runs}

        if not explicit_refs:
            direct_snap_id = f"snap_{player_run.run_id}_{comp_key}"
            try:
                track, segments = self.store.load_track_snapshot(
                    direct_snap_id, eligible_reference_run_ids=eligible_ids
                )
                return track, segments, direct_snap_id
            except KeyError:
                pass

            for hyp in self.store.list_hypotheses(comparability_key=comp_key):
                if hyp.track_snapshot_id is not None:
                    try:
                        track, segments = self.store.load_track_snapshot(
                            hyp.track_snapshot_id, eligible_reference_run_ids=eligible_ids
                        )
                        return track, segments, hyp.track_snapshot_id
                    except KeyError:
                        continue

        if not ref_runs:
            return None
        track = infer_track_geometry_from_runs(ref_runs)
        segments = partition_segments(track)
        ref_sig = ",".join(sorted(r.run_id for r in ref_runs))
        return track, segments, f"inferred:{ref_sig}"

    def _compute_alignment_cached(
        self,
        player_run: CanonicalRun,
        ref_runs: list[CanonicalRun],
        *,
        explicit_refs: bool,
    ) -> tuple[TrackGeometry, list[TrackSegment], AlignedTrajectory, list[SegmentOutcome]] | None:
        resolved = self._resolve_track_and_segments(
            player_run, ref_runs, explicit_refs=explicit_refs
        )
        if resolved is None:
            return None
        track, segments, snap_key = resolved

        cache_key = (
            player_run.run_id,
            player_run.created_at.isoformat(),
            len(player_run.observations),
            player_run.outcome.total_time_ms,
            snap_key,
        )
        with self._db_lock:
            cached = self._cache.get(cache_key)
            if cached is not None:
                self._cache.move_to_end(cache_key)
                return cached

        aligned = align_run_to_track(player_run, track)
        seg_outcomes = compute_segment_outcomes(player_run, aligned, segments)
        entry = (track, segments, aligned, seg_outcomes)
        with self._db_lock:
            self._cache[cache_key] = entry
            if len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
        return entry

    def build_run_projection(
        self,
        run_id: str,
        *,
        reference_run_ids: list[str] | None = None,
        sample_step_m: int = 1,
    ) -> RunProjectionDTO:
        """Build complete read-only spatial, segment, attribution, and report DTOs."""
        with lifecycle_operation_lock(self.store.base_dir):
            assert_comparability_ready(self.store.base_dir)
            self._sync_external_db_changes()
            player_run = self.store.load_run(run_id)
            comp_key = player_run.context.comparability_key()
            curations = self._curations()
            explicit_refs = bool(reference_run_ids)

            if reference_run_ids:
                ref_runs = [self.store.load_run(rid) for rid in reference_run_ids]
                for ref in ref_runs:
                    if (
                        ref.run_id in curations
                        or not ref.context.is_reference
                        or not ref.outcome.valid_run
                    ):
                        raise ValueError(
                            f"Reference run {ref.run_id} is not eligible for projection"
                        )
                    if ref.context.comparability_key() != comp_key:
                        raise ValueError(
                            f"Reference run {ref.run_id} is not comparable "
                            f"to run {player_run.run_id}"
                        )
            else:
                ref_runs = [
                    ref
                    for ref in self.store.list_runs(comparability_key=comp_key, is_reference=True)
                    if ref.run_id not in curations and ref.outcome.valid_run
                ]

            attributions = self.store.list_attributions(run_id)
            eligible_ref_ids = {ref.run_id for ref in ref_runs}
            # Stored analyses remain available through history APIs. Future projections and
            # reports must not reuse conclusions supported by retired references.
            attributions = [
                attr for attr in attributions if set(attr.reference_run_ids) <= eligible_ref_ids
            ]
            eligible_attr_ids = {attr.attribution_id for attr in attributions}
            hypotheses: list[CoachingHypothesis] = [
                h
                for h in self.store.list_hypotheses(comparability_key=comp_key)
                if (h.hypothesis_id.startswith(f"hyp_{run_id}_") or run_id in h.baseline_run_ids)
                and h.attribution_id in eligible_attr_ids
                and not (set(h.baseline_run_ids) | set(h.followup_run_ids)) & set(curations)
                and (
                    h.track_snapshot_id is None
                    or (
                        bool(self.store.snapshot_reference_ids(h.track_snapshot_id))
                        and set(self.store.snapshot_reference_ids(h.track_snapshot_id))
                        <= eligible_ref_ids
                    )
                )
            ]
            summary = self.summarize_run(player_run, has_attributions=bool(attributions))

            computed = self._compute_alignment_cached(
                player_run, ref_runs, explicit_refs=explicit_refs
            )
            if computed is None:
                return RunProjectionDTO(
                    run=summary,
                    track=None,
                    aligned=None,
                    segment_outcomes=player_run.outcome.segment_outcomes,
                    attributions=attributions,
                    hypotheses=[HypothesisViewDTO.from_m1(h) for h in hypotheses],
                    report=None,
                )

            track, segments, aligned, seg_outcomes = computed
            step = max(1, int(sample_step_m))
            idx = _stride_indices(len(track.s_grid_m), step)

            left_pts = (
                track.centerline_points + track.normals * track.corridor_half_width_m[:, None]
            )
            right_pts = (
                track.centerline_points - track.normals * track.corridor_half_width_m[:, None]
            )

            valid_lines_dto = [
                ReferenceLineDTO(
                    line_id=line.line_id,
                    run_ids=list(line.run_ids),
                    points_xz=_xz_pairs(line.points, idx),
                    speed_kmh=_float_series(line.speed_ms * 3.6, idx),
                    total_time_ms=float(line.total_time_ms),
                )
                for line in track.valid_lines
            ]

            track_dto = TrackCorridorDTO(
                map_or_seed=track.map_or_seed,
                comparability_key=track.comparability_key,
                total_length_m=float(track.total_length_m),
                s_grid_m=_float_series(track.s_grid_m, idx),
                centerline_xz=_xz_pairs(track.centerline_points, idx),
                left_boundary_xz=_xz_pairs(left_pts, idx),
                right_boundary_xz=_xz_pairs(right_pts, idx),
                surfaces=[track.surfaces[int(i)] for i in idx],
                valid_lines=valid_lines_dto,
                segments=segments,
                provenance=track.provenance,
            )

            matched_line = next(
                line for line in track.valid_lines if line.line_id == aligned.matched_line_id
            )
            player_pts_3d = (
                track.centerline_points + track.normals * aligned.lateral_offset_vs_track_m[:, None]
            )

            aligned_dto = AlignedSeriesDTO(
                run_id=aligned.run_id,
                matched_line_id=aligned.matched_line_id,
                s_grid_m=_float_series(aligned.s_grid_m, idx),
                player_xz=_xz_pairs(player_pts_3d, idx),
                cum_delta_ms=_float_series(aligned.cum_delta_ms, idx),
                speed_delta_kmh=_float_series(aligned.speed_delta_kmh, idx),
                player_speed_kmh=_float_series(aligned.speed_kmh, idx),
                ref_speed_kmh=_float_series(matched_line.speed_ms * 3.6, idx),
                lateral_offset_vs_track_m=_float_series(aligned.lateral_offset_vs_track_m, idx),
                lateral_offset_vs_line_m=_float_series(aligned.lateral_offset_vs_line_m, idx),
                pace_delta_ms_per_m=_float_series(aligned.pace_delta_ms_per_m, idx),
                steer=_float_series(aligned.steer, idx),
                throttle=_float_series(aligned.throttle, idx),
                brake=_float_series(aligned.brake, idx),
                alignment_rms_error_m=float(aligned.alignment_rms_error_m),
                covered_s_max_m=float(aligned.covered_s_max_m),
                coverage_ratio=float(aligned.coverage_ratio),
                completed_track=aligned.completed_track,
                route_divergences=list(aligned.route_divergences),
            )

            report: CoachingReport | None = None
            if ref_runs:
                report = compose_coaching_report(
                    player_run=player_run,
                    ref_runs=ref_runs,
                    attributions=attributions,
                    hypotheses=hypotheses,
                    track=track,
                    player_aligned=aligned,
                )

            return RunProjectionDTO(
                run=summary,
                track=track_dto,
                aligned=aligned_dto,
                segment_outcomes=seg_outcomes,
                attributions=attributions,
                hypotheses=[HypothesisViewDTO.from_m1(h) for h in hypotheses],
                report=report,
            )

    def get_weakness_summary(self, *, player_id: str, comparability_key: str) -> WeaknessSummaryDTO:
        self._sync_external_db_changes()
        raw = self.store.get_player_weakness_summary(
            player_id=player_id,
            comparability_key=comparability_key,
            excluded_run_ids=set(self._curations()),
        )
        items: list[WeaknessItemDTO] = []
        for key, stats in raw.items():
            seg_id, _, factor = key.partition(":")
            items.append(
                WeaknessItemDTO(
                    key=key,
                    segment_id=seg_id,
                    primary_factor=factor,
                    count=int(stats["count"]),
                    total_median_deficit_ms=round(float(stats["total_median_deficit_ms"]), 2),
                    latest_confidence=round(float(stats["latest_confidence"]), 3),
                )
            )
        items.sort(key=lambda x: (-x.total_median_deficit_ms, -x.count, x.segment_id))
        return WeaknessSummaryDTO(
            player_id=player_id, comparability_key=comparability_key, items=items
        )
