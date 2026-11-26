"""Deterministic Python HUD state machine mirroring Openplanet overlay semantics."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from vektor.core.schema import CanonicalRun
from vektor.overlay.models import (
    OverlayBrief,
    OverlayCueTarget,
    OverlayFeedbackFlash,
    OverlayFrameState,
    OverlayPredicateTarget,
)


def _predicate_satisfied(pred: OverlayPredicateTarget, value: float) -> bool:
    """Mirror BehaviorPredicate.is_satisfied without mutating or verifying M1 state."""
    if pred.operator == "le":
        return value <= pred.target_low
    if pred.operator == "ge":
        return value >= pred.target_low
    if pred.operator == "between":
        upper = pred.target_high if pred.target_high is not None else pred.target_low
        return pred.target_low <= value <= upper
    if pred.operator == "delta_le":
        return (value - pred.baseline_value) <= pred.target_low
    return False


def _format_metric(value: float, unit: str) -> str:
    if unit == "ratio":
        return f"{value * 100.0:.0f}%"
    if unit in {"ms", "km/h"}:
        return f"{value:.1f} {unit}"
    return f"{value:.2f} {unit}" if unit else f"{value:.2f}"


@dataclass
class _CueAccumulator:
    """Mutable per-segment telemetry aggregator matching M1 segments.py formulas."""

    cue: OverlayCueTarget
    entered: bool = False
    completed: bool = False
    sample_count: int = 0
    first_t_ms: int | None = None
    last_t_ms: int | None = None
    entry_speed_kmh: float = 0.0
    exit_speed_kmh: float = 0.0
    min_speed_kmh: float = float("inf")
    apex_abs_lat_m: float = 0.0
    station_abs_lats: dict[int, float] = field(default_factory=dict)
    total_dt_ms: float = 0.0
    brake_overlap_dt_ms: float = 0.0
    throttle_dt_ms: float = 0.0
    prev_nz_steer_sign: int = 0
    steer_reversals: int = 0

    def reset(self) -> None:
        self.entered = False
        self.completed = False
        self.sample_count = 0
        self.first_t_ms = None
        self.last_t_ms = None
        self.entry_speed_kmh = 0.0
        self.exit_speed_kmh = 0.0
        self.min_speed_kmh = float("inf")
        self.apex_abs_lat_m = 0.0
        self.station_abs_lats.clear()
        self.total_dt_ms = 0.0
        self.brake_overlap_dt_ms = 0.0
        self.throttle_dt_ms = 0.0
        self.prev_nz_steer_sign = 0
        self.steer_reversals = 0

    def record(
        self,
        *,
        t_ms: int,
        station_idx: int,
        speed_kmh: float,
        lat_vs_line_m: float,
        steer: float,
        throttle: float,
        brake: float,
        default_dt_ms: float = 1000.0 / 60.0,
    ) -> None:
        if not self.entered:
            self.entered = True
            self.first_t_ms = t_ms
            self.entry_speed_kmh = speed_kmh

        dt_ms = default_dt_ms
        if self.last_t_ms is not None:
            raw_dt = float(t_ms - self.last_t_ms)
            dt_ms = max(0.0, min(raw_dt, 250.0))

        self.last_t_ms = t_ms
        self.sample_count += 1
        self.exit_speed_kmh = speed_kmh
        abs_lat = abs(lat_vs_line_m)
        self.station_abs_lats[station_idx] = abs_lat

        if speed_kmh < self.min_speed_kmh:
            self.min_speed_kmh = speed_kmh
            self.apex_abs_lat_m = abs_lat

        self.total_dt_ms += dt_ms
        if brake > 0.1 and abs(steer) > 0.25:
            self.brake_overlap_dt_ms += dt_ms
        if throttle > 0.85:
            self.throttle_dt_ms += dt_ms

        if abs(steer) > 0.1:
            sign = 1 if steer > 0.0 else -1
            if self.prev_nz_steer_sign != 0 and sign != self.prev_nz_steer_sign:
                self.steer_reversals += 1
            self.prev_nz_steer_sign = sign

    def compute_metrics(self) -> dict[str, float]:
        elapsed_ms = float(
            max(0, (self.last_t_ms or 0) - (self.first_t_ms or 0))
            if self.first_t_ms is not None and self.last_t_ms is not None
            else self.total_dt_ms
        )
        mean_abs_lat = (
            float(sum(self.station_abs_lats.values()) / len(self.station_abs_lats))
            if self.station_abs_lats
            else 0.0
        )
        denom_dt = max(1.0, self.total_dt_ms)
        return {
            "brake_overlap_ms": float(self.brake_overlap_dt_ms),
            "exit_speed_kmh": float(self.exit_speed_kmh),
            "entry_speed_kmh": float(self.entry_speed_kmh),
            "min_speed_kmh": float(self.min_speed_kmh if self.sample_count > 0 else 0.0),
            "apex_abs_lateral_offset_m": float(self.apex_abs_lat_m),
            "mean_abs_lateral_offset_m": mean_abs_lat,
            "throttle_ratio": float(self.throttle_dt_ms / denom_dt),
            "steer_reversal_rate": float(self.steer_reversals / max(0.1, elapsed_ms / 1000.0)),
        }


class OverlayStateMachine:
    """Deterministic Python state machine mirroring the in-game Openplanet HUD."""

    def __init__(self, brief: OverlayBrief) -> None:
        self.brief = brief
        self._s_grid = np.array([p.s_m for p in brief.track_points], dtype=np.float64)
        self._pts = np.array([[p.x, p.y, p.z] for p in brief.track_points], dtype=np.float64)
        self._normals_xz = np.array([[p.nx, p.nz] for p in brief.track_points], dtype=np.float64)
        self._ref_t = np.array([p.ref_t_ms for p in brief.track_points], dtype=np.float64)
        self._ref_speed_kmh = np.array(
            [p.ref_speed_kmh for p in brief.track_points], dtype=np.float64
        )
        self._ref_lat = np.array(
            [p.ref_lateral_offset_m for p in brief.track_points], dtype=np.float64
        )
        self._ds = (
            max(0.25, float(np.median(np.diff(self._s_grid)))) if len(self._s_grid) > 1 else 2.0
        )

        self._k_prev = 0
        self._max_s_m = 0.0
        self._last_t_ms: int | None = None
        self._respawn_resets = 0
        self._active_flash: OverlayFeedbackFlash | None = None
        self._accs: list[_CueAccumulator] = [_CueAccumulator(cue=c) for c in brief.cues]

    def reset(self) -> None:
        self._k_prev = 0
        self._max_s_m = 0.0
        self._last_t_ms = None
        self._respawn_resets = 0
        self._active_flash = None
        for acc in self._accs:
            acc.reset()

    def _segment_for_s(self, s_m: float) -> str | None:
        for seg in self.brief.segments:
            if seg.s_start_m <= s_m <= seg.s_end_m:
                return seg.segment_id
        return self.brief.segments[-1].segment_id if self.brief.segments else None

    def _evaluate_flash(self, acc: _CueAccumulator, t_ms: int) -> OverlayFeedbackFlash:
        cue = acc.cue
        flash_ms = int(round(self.brief.flash_duration_s * 1000.0))
        if acc.sample_count < 2 or any(not p.live_supported for p in cue.predicates):
            return OverlayFeedbackFlash(
                hypothesis_id=cue.hypothesis_id,
                segment_id=cue.segment_id,
                verdict="info",
                headline=f"{cue.segment_id}: crossed",
                detail="Verify in Vektor for statistical outcome",
                triggered_t_ms=t_ms,
                expires_t_ms=t_ms + flash_ms,
            )

        metrics = acc.compute_metrics()
        passed_count = 0
        first_fail: tuple[OverlayPredicateTarget, float] | None = None
        for pred in cue.predicates:
            measured = metrics.get(pred.metric_key, 0.0)
            if _predicate_satisfied(pred, measured):
                passed_count += 1
            elif first_fail is None:
                first_fail = (pred, measured)

        total = len(cue.predicates)
        primary = cue.predicates[0]
        primary_val = metrics.get(primary.metric_key, 0.0)
        if first_fail is None:
            return OverlayFeedbackFlash(
                hypothesis_id=cue.hypothesis_id,
                segment_id=cue.segment_id,
                verdict="passed",
                headline=f"{cue.segment_id}: Target hit ({passed_count}/{total})",
                detail=(
                    f"{primary.metric_key} {_format_metric(primary_val, primary.unit)} "
                    f"(target {_format_metric(primary.target_low, primary.unit)})"
                ),
                triggered_t_ms=t_ms,
                expires_t_ms=t_ms + flash_ms,
            )

        fail_pred, fail_val = first_fail
        return OverlayFeedbackFlash(
            hypothesis_id=cue.hypothesis_id,
            segment_id=cue.segment_id,
            verdict="missed",
            headline=f"{cue.segment_id}: Target missed ({passed_count}/{total})",
            detail=(
                f"{fail_pred.metric_key} {_format_metric(fail_val, fail_pred.unit)} vs "
                f"{_format_metric(fail_pred.target_low, fail_pred.unit)}"
            ),
            triggered_t_ms=t_ms,
            expires_t_ms=t_ms + flash_ms,
        )

    def _project_position(
        self,
        *,
        t_ms: int,
        x: float,
        y: float,
        z: float,
        speed_ms: float,
    ) -> tuple[int, float, float, float, float, bool]:
        pos = np.array([x, y, z], dtype=np.float64)
        n_grid = len(self._s_grid)

        if self._last_t_ms is None:
            lo, hi = 0, min(n_grid, 30)
            dt_s = 0.016
        else:
            dt_s = max(0.016, (t_ms - self._last_t_ms) / 1000.0)
            step = max(12, int(speed_ms * dt_s * 2.5 / self._ds) + 5)
            lo = max(0, self._k_prev - 2)
            hi = min(n_grid, self._k_prev + step)

        window = self._pts[lo:hi]
        dists = np.linalg.norm(window - pos, axis=1)
        best_local_off = int(np.argmin(dists))
        min_local_dist = float(dists[best_local_off])
        k = lo + best_local_off
        respawned = False

        if min_local_dist > self.brief.respawn_deviation_m:
            all_dists = np.linalg.norm(self._pts - pos, axis=1)
            k_full = int(np.argmin(all_dists))
            if float(all_dists[k_full]) < min_local_dist:
                k = k_full
                respawned = True

        self._k_prev = k
        u = 0.0
        s_est = float(self._s_grid[k])
        if k < n_grid - 1:
            seg_vec = self._pts[k + 1] - self._pts[k]
            seg_len2 = float(np.dot(seg_vec, seg_vec))
            if seg_len2 > 1e-9:
                u = float(np.clip(np.dot(pos - self._pts[k], seg_vec) / seg_len2, 0.0, 1.0))
                s_est = float(self._s_grid[k] + u * (self._s_grid[k + 1] - self._s_grid[k]))

        if respawned:
            self._max_s_m = s_est
            self._respawn_resets += 1
        else:
            if s_est < self._max_s_m:
                s_est = self._max_s_m
            else:
                self._max_s_m = s_est

        if k < n_grid - 1:
            ref_t = float(self._ref_t[k] + u * (self._ref_t[k + 1] - self._ref_t[k]))
            ref_spd = float(
                self._ref_speed_kmh[k] + u * (self._ref_speed_kmh[k + 1] - self._ref_speed_kmh[k])
            )
            ref_lat = float(self._ref_lat[k] + u * (self._ref_lat[k + 1] - self._ref_lat[k]))
            track_lat = float(
                (x - self._pts[k, 0]) * self._normals_xz[k, 0]
                + (z - self._pts[k, 2]) * self._normals_xz[k, 1]
            )
            lat_next = float(
                (x - self._pts[k + 1, 0]) * self._normals_xz[k + 1, 0]
                + (z - self._pts[k + 1, 2]) * self._normals_xz[k + 1, 1]
            )
            track_lat = float(track_lat + u * (lat_next - track_lat))
        else:
            ref_t = float(self._ref_t[k])
            ref_spd = float(self._ref_speed_kmh[k])
            ref_lat = float(self._ref_lat[k])
            track_lat = float(
                (x - self._pts[k, 0]) * self._normals_xz[k, 0]
                + (z - self._pts[k, 2]) * self._normals_xz[k, 1]
            )

        lat_vs_line = track_lat - ref_lat
        return k, s_est, ref_t, ref_spd, lat_vs_line, respawned

    def step(
        self,
        *,
        t_ms: int,
        x: float,
        y: float,
        z: float,
        speed_ms: float,
        steer: float = 0.0,
        throttle: float = 0.0,
        brake: float = 0.0,
        finished: bool = False,
    ) -> OverlayFrameState:
        """Advance the overlay HUD state machine by one telemetry frame."""
        speed_kmh = float(speed_ms * 3.6)

        if t_ms < 0:
            self._last_t_ms = t_ms
            return OverlayFrameState(
                t_ms=t_ms,
                mode="prestart",
                s_m=0.0,
                speed_kmh=speed_kmh,
                delta_ms=None,
                delta_speed_kmh=None,
                lateral_offset_vs_line_m=None,
                current_segment_id=self.brief.segments[0].segment_id
                if self.brief.segments
                else None,
                active_cue=self.brief.cues[0] if self.brief.cues else None,
                flash=None,
                respawn_resets=self._respawn_resets,
            )

        k, s_m, ref_t_ms, ref_speed_kmh, lat_vs_line, respawned = self._project_position(
            t_ms=t_ms, x=x, y=y, z=z, speed_ms=speed_ms
        )
        self._last_t_ms = t_ms

        if respawned:
            for acc in self._accs:
                if s_m <= acc.cue.s_end_m:
                    acc.reset()

        for acc in self._accs:
            if acc.completed:
                continue
            if acc.cue.s_start_m <= s_m <= acc.cue.s_end_m:
                acc.record(
                    t_ms=t_ms,
                    station_idx=k,
                    speed_kmh=speed_kmh,
                    lat_vs_line_m=lat_vs_line,
                    steer=steer,
                    throttle=throttle,
                    brake=brake,
                )
            elif acc.entered and s_m > acc.cue.s_end_m:
                acc.completed = True
                self._active_flash = self._evaluate_flash(acc, t_ms)

        if self._active_flash is not None and t_ms > self._active_flash.expires_t_ms:
            self._active_flash = None

        active_cue: OverlayCueTarget | None = None
        if not finished:
            for acc in self._accs:
                if not acc.completed and acc.cue.cue_start_m <= s_m <= acc.cue.s_end_m:
                    active_cue = acc.cue
                    break

        mode = "finished" if finished else "racing"
        return OverlayFrameState(
            t_ms=t_ms,
            mode=mode,
            s_m=s_m,
            speed_kmh=speed_kmh,
            delta_ms=float(t_ms) - ref_t_ms,
            delta_speed_kmh=speed_kmh - ref_speed_kmh,
            lateral_offset_vs_line_m=lat_vs_line,
            current_segment_id=self._segment_for_s(s_m),
            active_cue=active_cue,
            flash=self._active_flash,
            respawn_resets=self._respawn_resets,
        )


def simulate_overlay_on_run(
    brief: OverlayBrief,
    run: CanonicalRun,
) -> list[OverlayFrameState]:
    """Replay every telemetry observation of a CanonicalRun through OverlayStateMachine."""
    machine = OverlayStateMachine(brief)
    frames: list[OverlayFrameState] = []
    obs = run.observations
    last_idx = len(obs) - 1
    for i, ob in enumerate(obs):
        frames.append(
            machine.step(
                t_ms=ob.t_ms,
                x=ob.pos.x,
                y=ob.pos.y,
                z=ob.pos.z,
                speed_ms=ob.speed_ms,
                steer=float(ob.inputs.get("steer", 0.0)),
                throttle=float(ob.inputs.get("throttle", 0.0)),
                brake=float(ob.inputs.get("brake", 0.0)),
                finished=(i == last_idx and run.outcome.completed),
            )
        )
    return frames
