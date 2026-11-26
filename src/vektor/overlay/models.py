"""Pydantic v2 contracts for M2-C compiled overlay briefs and live HUD state."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class OverlayCenterlinePoint(BaseModel):
    """Single resampled track station carrying 3D centerline, reference pace & lateral offset."""

    model_config = ConfigDict(frozen=True)

    s_m: float
    x: float
    y: float
    z: float
    nx: float
    nz: float
    corridor_half_width_m: float
    ref_t_ms: float
    ref_speed_kmh: float
    ref_x: float
    ref_z: float
    ref_lateral_offset_m: float


class OverlaySegmentSummary(BaseModel):
    """Track segment boundary projected into the brief."""

    model_config = ConfigDict(frozen=True)

    segment_id: str
    index: int
    kind: Literal["straight", "corner", "chicane"]
    s_start_m: float
    s_end_m: float
    ref_elapsed_ms: float
    dominant_surface: str


class OverlayPredicateTarget(BaseModel):
    """Exact M1 BehaviorPredicate mirrored cleanly without modifying thresholds."""

    model_config = ConfigDict(frozen=True)

    metric_key: str
    operator: Literal["le", "ge", "between", "delta_le"]
    target_low: float
    target_high: float | None = None
    baseline_value: float
    unit: str
    live_supported: bool = True


class OverlayCueTarget(BaseModel):
    """Single prioritized active coaching drill & lookahead window derived from M1 hypotheses."""

    model_config = ConfigDict(frozen=True)

    hypothesis_id: str
    attribution_id: str
    priority: int = Field(ge=1)
    segment_id: str
    s_start_m: float
    s_end_m: float
    onset_s_m: float
    cue_start_m: float
    short_drill: str
    statement: str
    status: str
    primary_metric_key: str
    predicates: list[OverlayPredicateTarget] = Field(min_length=1)
    expected_gain_ms_low: float
    expected_gain_ms_high: float
    ref_elapsed_ms: float


class OverlayBrief(BaseModel):
    """Pre-compiled track + reference + active hypothesis brief consumed by Openplanet & mirror."""

    model_config = ConfigDict(frozen=True)

    brief_version: str
    generated_at: str
    map_uid: str
    map_name: str | None = None
    ruleset: str
    comparability_key: str
    total_length_m: float
    sample_step_m: float
    matched_line_id: str
    valid_line_count: int = Field(ge=1)
    ref_total_time_ms: float
    lookahead_m: float
    flash_duration_s: float
    respawn_deviation_m: float
    pinned_hypothesis_id: str | None = None
    track_points: list[OverlayCenterlinePoint] = Field(min_length=2)
    segments: list[OverlaySegmentSummary] = Field(default_factory=list)
    cues: list[OverlayCueTarget] = Field(default_factory=list)


class OverlayFeedbackFlash(BaseModel):
    """Ephemeral informational post-segment feedback shown briefly after crossing s_end_m."""

    model_config = ConfigDict(frozen=True)

    hypothesis_id: str
    segment_id: str
    verdict: Literal["passed", "missed", "info"]
    headline: str
    detail: str
    triggered_t_ms: int
    expires_t_ms: int


class OverlayFrameState(BaseModel):
    """Single deterministic HUD frame state produced by OverlayStateMachine & live simulator."""

    model_config = ConfigDict(frozen=True)

    t_ms: int
    mode: Literal["prestart", "racing", "finished"]
    s_m: float
    speed_kmh: float
    delta_ms: float | None = None
    delta_speed_kmh: float | None = None
    lateral_offset_vs_line_m: float | None = None
    current_segment_id: str | None = None
    active_cue: OverlayCueTarget | None = None
    flash: OverlayFeedbackFlash | None = None
    respawn_resets: int = 0
