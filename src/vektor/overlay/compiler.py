"""Read-only M2-C brief compiler converting M1 runs, geometry & hypotheses into OverlayBrief."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime

import numpy as np

from vektor.alignment.segments import TrackSegment, partition_segments
from vektor.alignment.spatial import align_run_to_track
from vektor.alignment.track_geometry import (
    ReferenceLine,
    TrackGeometry,
    infer_track_geometry_from_runs,
)
from vektor.core.schema import (
    BehaviorPredicate,
    CanonicalRun,
    CoachingHypothesis,
    HypothesisStatus,
    PerformanceAttribution,
)
from vektor.overlay.models import (
    OverlayBrief,
    OverlayCenterlinePoint,
    OverlayCueTarget,
    OverlayPredicateTarget,
    OverlaySegmentSummary,
)
from vektor.overlay.prefs import OverlayPrefs, OverlayPrefsStore
from vektor.practice.tombstones import (
    lifecycle_operation_lock,
    list_excluded_run_ids,
    list_pending_delete_run_ids,
)
from vektor.storage.comparability import assert_comparability_ready
from vektor.storage.store import LocalRunStore

SUPPORTED_LIVE_METRIC_KEYS: frozenset[str] = frozenset(
    {
        "brake_overlap_ms",
        "exit_speed_kmh",
        "entry_speed_kmh",
        "min_speed_kmh",
        "apex_abs_lateral_offset_m",
        "mean_abs_lateral_offset_m",
        "throttle_ratio",
        "steer_reversal_rate",
    }
)

_ACTIVE_HYPOTHESIS_STATUSES: frozenset[HypothesisStatus] = frozenset(
    {HypothesisStatus.PROPOSED, HypothesisStatus.TESTING}
)


class OverlayNotFoundError(LookupError):
    """Raised when a requested map/ruleset/hypothesis context does not exist."""


class OverlayNoReferencesError(ValueError):
    """Raised when no comparable reference runs exist to compile an overlay brief."""


class OverlayValidationError(ValueError):
    """Raised when pin or comparability arguments violate (map_uid, ruleset) isolation."""


@dataclass(frozen=True, slots=True)
class ResolvedOverlayContext:
    """Resolved comparability context isolated strictly to (map_uid, ruleset)."""

    map_uid: str
    map_name: str | None
    ruleset: str
    comparability_key: str
    comp_runs: list[CanonicalRun]
    ref_runs: list[CanonicalRun]
    player_runs: list[CanonicalRun]
    hypotheses: list[CoachingHypothesis]
    pinned_hypothesis_id: str | None


def _runs_for_map_ruleset(
    store: LocalRunStore,
    map_uid: str,
    ruleset: str,
) -> list[CanonicalRun]:
    unavailable = list_excluded_run_ids(store.base_dir) | list_pending_delete_run_ids(
        store.base_dir
    )
    return [
        r
        for r in store.list_runs()
        if r.context.map_or_seed == map_uid
        and r.context.ruleset == ruleset
        and r.run_id not in unavailable
    ]


def resolve_overlay_context(
    store: LocalRunStore,
    *,
    map_uid: str,
    ruleset: str = "standard_no_tas",
    prefs_store: OverlayPrefsStore | None = None,
    comparability_key: str | None = None,
    hypothesis_id: str | None = None,
) -> ResolvedOverlayContext:
    """Resolve runs & hypotheses isolated strictly to (map_uid, ruleset)."""
    with lifecycle_operation_lock(store.base_dir):
        assert_comparability_ready(store.base_dir)
        matching = _runs_for_map_ruleset(store, map_uid, ruleset)
        if not matching:
            raise OverlayNotFoundError(
                f"No runs recorded for map '{map_uid}' under ruleset '{ruleset}'"
            )

        runs_by_ck: dict[str, list[CanonicalRun]] = {}
        for run in matching:
            runs_by_ck.setdefault(run.context.comparability_key(), []).append(run)

        # Sort comparability keys newest-first (preferring groups with reference runs).
        ck_order = sorted(
            runs_by_ck.keys(),
            key=lambda ck: (
                any(r.context.is_reference for r in runs_by_ck[ck]),
                max(r.created_at for r in runs_by_ck[ck]),
            ),
            reverse=True,
        )

        pin = prefs_store.get_pin(map_uid) if prefs_store is not None else None
        pin_in_scope = pin is not None and pin.comparability_key in runs_by_ck

        chosen_ck: str
        if comparability_key is not None:
            if comparability_key not in runs_by_ck:
                raise OverlayValidationError(
                    f"Comparability key '{comparability_key}' does not match "
                    f"map '{map_uid}' / ruleset '{ruleset}'"
                )
            chosen_ck = comparability_key
        elif pin_in_scope and pin is not None:
            chosen_ck = pin.comparability_key
        else:
            chosen_ck = ck_order[0]

        comp_runs = runs_by_ck[chosen_ck]
        ref_runs = [r for r in comp_runs if r.context.is_reference and r.outcome.valid_run]
        if not ref_runs:
            raise OverlayNoReferencesError(
                f"No reference runs available for map '{map_uid}' ({ruleset})"
            )

        player_runs = sorted(
            (r for r in comp_runs if not r.context.is_reference),
            key=lambda r: r.created_at,
            reverse=True,
        )
        hypotheses = store.list_hypotheses(comparability_key=chosen_ck)
        eligible_ids = {run.run_id for run in comp_runs}
        ref_ids = {run.run_id for run in ref_runs}
        attrs = {
            attr.attribution_id: attr
            for run in player_runs
            for attr in store.list_attributions(run.run_id)
            if set(attr.reference_run_ids) <= ref_ids
        }
        hypotheses = [
            hyp
            for hyp in hypotheses
            if set(hyp.baseline_run_ids) <= eligible_ids
            and set(hyp.followup_run_ids) <= eligible_ids
            and hyp.attribution_id in attrs
            and (
                hyp.track_snapshot_id is None
                or (
                    bool(store.snapshot_reference_ids(hyp.track_snapshot_id))
                    and set(store.snapshot_reference_ids(hyp.track_snapshot_id)) <= ref_ids
                )
            )
        ]
        hyp_ids = {h.hypothesis_id for h in hypotheses}

        chosen_hyp_id: str | None = None
        if hypothesis_id is not None:
            if hypothesis_id not in hyp_ids:
                raise OverlayValidationError(
                    f"Hypothesis '{hypothesis_id}' does not belong to comparability '{chosen_ck}'"
                )
            chosen_hyp_id = hypothesis_id
        elif pin_in_scope and pin is not None and pin.hypothesis_id in hyp_ids:
            chosen_hyp_id = pin.hypothesis_id

        named_runs = sorted(
            (r for r in comp_runs if r.context.map_name),
            key=lambda r: r.created_at,
            reverse=True,
        )
        from vektor.adapters.trackmania.map_names import local_map_names

        map_name = local_map_names().resolve(
            map_uid, named_runs[0].context.map_name if named_runs else None
        )

        return ResolvedOverlayContext(
            map_uid=map_uid,
            map_name=map_name,
            ruleset=ruleset,
            comparability_key=chosen_ck,
            comp_runs=comp_runs,
            ref_runs=ref_runs,
            player_runs=player_runs,
            hypotheses=hypotheses,
            pinned_hypothesis_id=chosen_hyp_id,
        )


def _resolve_track_and_segments(
    store: LocalRunStore,
    ctx: ResolvedOverlayContext,
) -> tuple[TrackGeometry, list[TrackSegment]]:
    """Prefer stored M1 snapshots read-only before inferring track geometry."""
    for hyp in ctx.hypotheses:
        if hyp.hypothesis_id == ctx.pinned_hypothesis_id and hyp.track_snapshot_id is not None:
            try:
                return store.load_track_snapshot(
                    hyp.track_snapshot_id,
                    eligible_reference_run_ids={r.run_id for r in ctx.ref_runs},
                )
            except KeyError:
                pass

    for run in ctx.player_runs:
        snap_id = f"snap_{run.run_id}_{ctx.comparability_key}"
        try:
            return store.load_track_snapshot(
                snap_id, eligible_reference_run_ids={r.run_id for r in ctx.ref_runs}
            )
        except KeyError:
            continue

    for hyp in ctx.hypotheses:
        if hyp.track_snapshot_id is not None:
            try:
                return store.load_track_snapshot(
                    hyp.track_snapshot_id,
                    eligible_reference_run_ids={r.run_id for r in ctx.ref_runs},
                )
            except KeyError:
                continue

    track = infer_track_geometry_from_runs(ctx.ref_runs)
    segments = partition_segments(track)
    return track, segments


def _select_matched_line(
    track: TrackGeometry,
    ctx: ResolvedOverlayContext,
) -> ReferenceLine:
    """Pick the racing line matching latest analyzed player run, or fastest valid line."""
    anchor: CanonicalRun | None = ctx.player_runs[0] if ctx.player_runs else None
    if anchor is not None and len(track.valid_lines) > 1:
        aligned = align_run_to_track(anchor, track)
        for line in track.valid_lines:
            if line.line_id == aligned.matched_line_id:
                return line
    return track.valid_lines[0]


def _stride_indices(length: int, step_m: float, s_grid_m: np.ndarray) -> np.ndarray:
    if length <= 2:
        return np.arange(length, dtype=int)
    ds = float(np.median(np.diff(s_grid_m)))
    stride = max(1, round(step_m / max(0.25, ds)))
    idx = np.arange(0, length, stride, dtype=int)
    if idx[-1] != length - 1:
        idx = np.append(idx, length - 1)
    return idx


def _build_attributions_index(
    store: LocalRunStore,
    ctx: ResolvedOverlayContext,
) -> dict[str, PerformanceAttribution]:
    index: dict[str, PerformanceAttribution] = {}
    candidate_ids = {r.run_id for r in ctx.player_runs}
    for hyp in ctx.hypotheses:
        candidate_ids.update(hyp.baseline_run_ids)
    for rid in candidate_ids:
        for attr in store.list_attributions(rid):
            if set(attr.reference_run_ids) <= {r.run_id for r in ctx.ref_runs}:
                index[attr.attribution_id] = attr
    return index


def _condense_drill(drill: str, primary: BehaviorPredicate) -> str:
    """Condense M1 recommended drill to a single crisp HUD line (<= 56 chars)."""
    collapsed = " ".join(drill.strip().split())
    if not collapsed:
        return f"Target {primary.metric_key} ({primary.target_low:g} {primary.unit})"[:56]
    for sep in (". ", "; ", " — "):
        if sep in collapsed:
            first = collapsed.split(sep, 1)[0].strip()
            if 8 <= len(first) <= 56:
                return first
    if len(collapsed) <= 56:
        return collapsed
    return collapsed[:53].rstrip() + "..."


def _to_overlay_predicate(pred: BehaviorPredicate) -> OverlayPredicateTarget:
    supported = pred.metric_key in SUPPORTED_LIVE_METRIC_KEYS and pred.operator in {
        "le",
        "ge",
        "between",
        "delta_le",
    }
    return OverlayPredicateTarget(
        metric_key=pred.metric_key,
        operator=pred.operator,
        target_low=float(pred.target_low),
        target_high=float(pred.target_high) if pred.target_high is not None else None,
        baseline_value=float(pred.baseline_value),
        unit=pred.unit,
        live_supported=supported,
    )


def _select_prioritized_cues(
    ctx: ResolvedOverlayContext,
    segments: list[TrackSegment],
    attrs_by_id: dict[str, PerformanceAttribution],
    matched_line: ReferenceLine,
    *,
    lookahead_m: float,
    max_cues: int = 3,
) -> list[OverlayCueTarget]:
    """Select pinned hypothesis + active PROPOSED/TESTING hypotheses into up to 3 cues."""
    seg_by_id = {s.segment_id: s for s in segments}
    run_created_at = {r.run_id: r.created_at for r in ctx.comp_runs}

    def hyp_recency(h: CoachingHypothesis) -> datetime:
        stamps = [run_created_at[rid] for rid in h.baseline_run_ids if rid in run_created_at]
        if stamps:
            return max(stamps)
        return datetime.min.replace(tzinfo=UTC)

    candidates: list[CoachingHypothesis] = []
    seen_ids: set[str] = set()

    if ctx.pinned_hypothesis_id is not None:
        for hyp in ctx.hypotheses:
            if hyp.hypothesis_id == ctx.pinned_hypothesis_id:
                candidates.append(hyp)
                seen_ids.add(hyp.hypothesis_id)
                break

    active = [
        h
        for h in ctx.hypotheses
        if h.hypothesis_id not in seen_ids and h.status in _ACTIVE_HYPOTHESIS_STATUSES
    ]
    active.sort(
        key=lambda h: (
            hyp_recency(h),
            float(h.expected_gain_ms_high),
            float(h.expected_gain_ms_low),
            h.hypothesis_id,
        ),
        reverse=True,
    )
    candidates.extend(active)

    cues: list[OverlayCueTarget] = []
    used_segments: set[str] = set()
    for hyp in candidates:
        if len(cues) >= max_cues:
            break
        if hyp.segment_id in used_segments:
            continue
        seg = seg_by_id.get(hyp.segment_id)
        if seg is None:
            continue

        attr = attrs_by_id.get(hyp.attribution_id)
        onset_s_m = float(attr.onset_s_m) if attr is not None else float(seg.s_start_m)
        anchor_s = min(onset_s_m, float(seg.s_start_m))
        cue_start_m = max(0.0, anchor_s - lookahead_m)
        cue_start_m = min(cue_start_m, max(0.0, float(seg.s_end_m) - 5.0))

        seg_ref_elapsed = float(
            np.interp(seg.s_end_m, matched_line.s_grid_m, matched_line.t_ms)
            - np.interp(seg.s_start_m, matched_line.s_grid_m, matched_line.t_ms)
        )
        preds = [_to_overlay_predicate(p) for p in hyp.target_predicates]
        primary = hyp.target_predicates[0]

        cues.append(
            OverlayCueTarget(
                hypothesis_id=hyp.hypothesis_id,
                attribution_id=hyp.attribution_id,
                priority=len(cues) + 1,
                segment_id=seg.segment_id,
                s_start_m=float(seg.s_start_m),
                s_end_m=float(seg.s_end_m),
                onset_s_m=onset_s_m,
                cue_start_m=cue_start_m,
                short_drill=_condense_drill(hyp.recommended_drill, primary),
                statement=hyp.statement,
                status=hyp.status.value,
                primary_metric_key=primary.metric_key,
                predicates=preds,
                expected_gain_ms_low=float(hyp.expected_gain_ms_low),
                expected_gain_ms_high=float(hyp.expected_gain_ms_high),
                ref_elapsed_ms=max(0.0, seg_ref_elapsed),
            )
        )
        used_segments.add(hyp.segment_id)
    return cues


def compile_overlay_brief(
    store: LocalRunStore,
    *,
    map_uid: str,
    ruleset: str = "standard_no_tas",
    prefs_store: OverlayPrefsStore | None = None,
    comparability_key: str | None = None,
    hypothesis_id: str | None = None,
    lookahead_m: float | None = None,
    flash_duration_s: float | None = None,
    respawn_deviation_m: float | None = None,
    sample_step_m: float | None = None,
) -> OverlayBrief:
    """Compile a deterministic, read-only OverlayBrief for (map_uid, ruleset)."""
    with lifecycle_operation_lock(store.base_dir):
        prefs = prefs_store.load() if prefs_store is not None else OverlayPrefs()
        eff_lookahead = float(lookahead_m if lookahead_m is not None else prefs.lookahead_m)
        eff_flash = float(
            flash_duration_s if flash_duration_s is not None else prefs.flash_duration_s
        )
        eff_respawn = float(
            respawn_deviation_m if respawn_deviation_m is not None else prefs.respawn_deviation_m
        )
        eff_step = float(sample_step_m if sample_step_m is not None else prefs.sample_step_m)

        ctx = resolve_overlay_context(
            store,
            map_uid=map_uid,
            ruleset=ruleset,
            prefs_store=prefs_store,
            comparability_key=comparability_key,
            hypothesis_id=hypothesis_id,
        )
        track, segments = _resolve_track_and_segments(store, ctx)
        matched_line = _select_matched_line(track, ctx)
        idx = _stride_indices(len(track.s_grid_m), eff_step, track.s_grid_m)

        track_points: list[OverlayCenterlinePoint] = []
        for raw_i in idx:
            i = int(raw_i)
            nx = float(track.normals[i, 0])
            nz = float(track.normals[i, 2])
            mag = math.hypot(nx, nz)
            if mag > 1e-9:
                nx /= mag
                nz /= mag
            else:
                nx, nz = 0.0, 1.0
            track_points.append(
                OverlayCenterlinePoint(
                    s_m=float(track.s_grid_m[i]),
                    x=float(track.centerline_points[i, 0]),
                    y=float(track.centerline_points[i, 1]),
                    z=float(track.centerline_points[i, 2]),
                    nx=nx,
                    nz=nz,
                    corridor_half_width_m=float(track.corridor_half_width_m[i]),
                    ref_t_ms=float(matched_line.t_ms[i]),
                    ref_speed_kmh=float(matched_line.speed_ms[i] * 3.6),
                    ref_x=float(matched_line.points[i, 0]),
                    ref_z=float(matched_line.points[i, 2]),
                    ref_lateral_offset_m=float(matched_line.lateral_offsets_vs_track_m[i]),
                )
            )

        seg_summaries = [
            OverlaySegmentSummary(
                segment_id=seg.segment_id,
                index=seg.index,
                kind=seg.kind,
                s_start_m=float(seg.s_start_m),
                s_end_m=float(seg.s_end_m),
                ref_elapsed_ms=max(
                    0.0,
                    float(
                        np.interp(seg.s_end_m, matched_line.s_grid_m, matched_line.t_ms)
                        - np.interp(seg.s_start_m, matched_line.s_grid_m, matched_line.t_ms)
                    ),
                ),
                dominant_surface=seg.dominant_surface,
            )
            for seg in segments
        ]

        attrs_by_id = _build_attributions_index(store, ctx)
        cues = _select_prioritized_cues(
            ctx,
            segments,
            attrs_by_id,
            matched_line,
            lookahead_m=eff_lookahead,
        )

        version_seed = json.dumps(
            {
                "comp_key": ctx.comparability_key,
                "matched_line_id": matched_line.line_id,
                "ref_total_time_ms": round(float(matched_line.total_time_ms), 3),
                "pinned": ctx.pinned_hypothesis_id,
                "cues": [c.model_dump(mode="json") for c in cues],
                "lookahead_m": eff_lookahead,
                "flash_duration_s": eff_flash,
                "respawn_deviation_m": eff_respawn,
                "sample_step_m": eff_step,
                "points": len(track_points),
            },
            sort_keys=True,
        )
        brief_version = hashlib.sha256(version_seed.encode("utf-8")).hexdigest()[:16]

        return OverlayBrief(
            brief_version=brief_version,
            generated_at=datetime.now(UTC).isoformat(),
            map_uid=ctx.map_uid,
            map_name=ctx.map_name,
            ruleset=ctx.ruleset,
            comparability_key=ctx.comparability_key,
            total_length_m=float(track.total_length_m),
            sample_step_m=eff_step,
            matched_line_id=matched_line.line_id,
            valid_line_count=len(track.valid_lines),
            ref_total_time_ms=float(matched_line.total_time_ms),
            lookahead_m=eff_lookahead,
            flash_duration_s=eff_flash,
            respawn_deviation_m=eff_respawn,
            pinned_hypothesis_id=ctx.pinned_hypothesis_id,
            track_points=track_points,
            segments=seg_summaries,
            cues=cues,
        )
