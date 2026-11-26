"""Five-layer epistemological run schema with provenance and context normalization."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class DataSource(StrEnum):
    """Origin class of a record so raw observables stay distinct from inferences."""

    GAME_TELEMETRY = "game_telemetry"
    REPLAY_FILE = "replay_file"
    MAP_GEOMETRY = "map_geometry"
    MANUAL_IMPORT = "manual_import"
    PUBLIC_API = "public_api"
    DERIVED = "derived"
    INFERRED = "inferred"


class Provenance(BaseModel):
    """Auditability and confidence metadata attached across all 5 schema layers."""

    model_config = ConfigDict(frozen=True)

    source: DataSource
    adapter_id: str
    adapter_version: str
    confidence: float = Field(ge=0.0, le=1.0)
    evidence_refs: list[str] = Field(default_factory=list)
    note: str | None = None


class Vec3(BaseModel):
    """3D spatial or velocity vector."""

    model_config = ConfigDict(frozen=True)

    x: float
    y: float
    z: float


class PublicSourcePolicy(BaseModel):
    """Explicit licensing & allowed-use guard for public reference data."""

    model_config = ConfigDict(frozen=True)

    origin_url: str
    retrieved_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    license_name: str
    allowed_uses: list[str] = Field(default_factory=lambda: ["benchmark_comparison"])
    ml_training_allowed: bool = False


class RunContext(BaseModel):
    """Normalization metadata ensuring only truly comparable runs are aligned."""

    model_config = ConfigDict(frozen=True)

    game: str
    game_version: str
    platform: str
    category: str
    ruleset: str
    map_or_seed: str
    map_name: str | None = None
    difficulty: str | None = None
    mod_state: str = "vanilla"
    patch: str | None = None
    timing_method: str = "igt_race_ms"
    is_reference: bool = False
    source_license: str | None = None
    public_policy: PublicSourcePolicy | None = None

    def comparability_key(self) -> str:
        """Return a stable comparability digest across game/category/ruleset/map/patch/timing."""
        parts = (
            self.game.strip().lower(),
            self.category.strip().lower(),
            self.ruleset.strip().lower(),
            self.map_or_seed.strip().lower(),
            (self.patch or "").strip().lower(),
            self.timing_method.strip().lower(),
        )
        payload = "|".join(parts).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()[:16]


class RawObservation(BaseModel):
    """Layer 1: Raw timestamped observable frame from telemetry, replay, or fixture."""

    model_config = ConfigDict(frozen=True)

    obs_id: str
    run_id: str
    seq: int = Field(ge=0)
    t_ms: int = Field(ge=0)
    pos: Vec3
    vel: Vec3
    speed_ms: float = Field(ge=0.0)
    heading: Vec3 | None = None
    up: Vec3 | None = None
    inputs: dict[str, float | int | bool] = Field(default_factory=dict)
    extras: dict[str, float | int | str | bool] = Field(default_factory=dict)
    provenance: Provenance


class NormalizedEvent(BaseModel):
    """Layer 2: Deterministic physical/gameplay event extracted from raw observations."""

    model_config = ConfigDict(frozen=True)

    event_id: str
    run_id: str
    t_start_ms: int = Field(ge=0)
    t_end_ms: int = Field(ge=0)
    s_start_m: float | None = None
    s_end_m: float | None = None
    event_type: str
    attributes: dict[str, float | int | str | bool] = Field(default_factory=dict)
    provenance: Provenance

    @model_validator(mode="after")
    def _validate_time_order(self) -> NormalizedEvent:
        if self.t_end_ms < self.t_start_ms:
            raise ValueError("NormalizedEvent.t_end_ms must be >= t_start_ms")
        return self


DecisionType = Literal["braking_decision", "line_decision", "throttle_decision"]


class InferredDecision(BaseModel):
    """Layer 3: Lean inferred player decision constrained to high-signal M1 types."""

    model_config = ConfigDict(frozen=True)

    decision_id: str
    run_id: str
    segment_id: str
    t_start_ms: int = Field(ge=0)
    t_end_ms: int = Field(ge=0)
    s_start_m: float
    s_end_m: float
    decision_type: DecisionType
    label: str
    parameters: dict[str, float | str] = Field(default_factory=dict)
    provenance: Provenance

    @model_validator(mode="after")
    def _validate_inferred_provenance(self) -> InferredDecision:
        if self.provenance.source != DataSource.INFERRED:
            raise ValueError("InferredDecision provenance.source must be DataSource.INFERRED")
        if self.t_end_ms < self.t_start_ms:
            raise ValueError("InferredDecision.t_end_ms must be >= t_start_ms")
        return self


class SegmentOutcome(BaseModel):
    """Layer 4: Measured segment-level physical and input summary."""

    model_config = ConfigDict(frozen=True)

    outcome_id: str
    run_id: str
    segment_id: str
    segment_kind: str
    s_start_m: float
    s_end_m: float
    elapsed_ms: float = Field(ge=0.0)
    entry_speed_kmh: float = Field(ge=0.0)
    min_speed_kmh: float = Field(ge=0.0)
    exit_speed_kmh: float = Field(ge=0.0)
    path_length_m: float = Field(ge=0.0)
    mean_abs_lateral_offset_m: float = Field(ge=0.0)
    incident_count: int = Field(default=0, ge=0)
    valid_segment: bool = True
    metrics: dict[str, float] = Field(default_factory=dict)
    provenance: Provenance


class RunOutcome(BaseModel):
    """Layer 4: Whole-run outcome summary."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    total_time_ms: float = Field(ge=0.0)
    completed: bool = True
    respawn_count: int = Field(default=0, ge=0)
    valid_run: bool = True
    segment_outcomes: list[SegmentOutcome] = Field(default_factory=list)


class AttributionFactor(StrEnum):
    """Candidate physical/behavioral explanations ranked per segment deficit."""

    ROUTE_DIVERGENCE = "route_divergence"
    INCIDENT_RESPAWN = "incident_respawn"
    ENTRY_CARRYOVER = "entry_carryover"
    BRAKING_PROFILE = "braking_profile"
    LINE_GEOMETRY = "line_geometry"
    THROTTLE_DEFICIT = "throttle_deficit"
    STEERING_SLIP_INSTABILITY = "steering_slip_instability"
    UNEXPLAINED = "unexplained"


SupportLabel = Literal[
    "most_supported_explanation",
    "plausible_alternative",
    "low_confidence_signal",
]


class PerformanceAttribution(BaseModel):
    """Layer 5: Ranked, uncertainty-bounded explanation candidate for a segment deficit."""

    model_config = ConfigDict(frozen=True)

    attribution_id: str
    target_run_id: str
    reference_run_ids: list[str] = Field(min_length=1)
    comparability_key: str
    segment_id: str
    rank: int = Field(ge=1)
    support_label: SupportLabel
    deficit_ms_low: float
    deficit_ms_median: float
    deficit_ms_high: float
    onset_s_m: float
    onset_offset_before_segment_m: float
    primary_factor: AttributionFactor
    alternative_factors: list[AttributionFactor] = Field(default_factory=list)
    sample_size_refs: int = Field(ge=1)
    sample_size_player_history: int = Field(default=0, ge=0)
    evidence_metrics: dict[str, float] = Field(default_factory=dict)
    explanation_summary: str
    provenance: Provenance

    @model_validator(mode="after")
    def _validate_bounds(self) -> PerformanceAttribution:
        if not (self.deficit_ms_low <= self.deficit_ms_median <= self.deficit_ms_high):
            raise ValueError(
                "Attribution bounds must satisfy deficit_ms_low <= median <= high"
            )
        return self


class HypothesisStatus(StrEnum):
    """Lifecycle states for falsifiable coaching hypotheses."""

    PROPOSED = "proposed"
    TESTING = "testing"
    SUPPORTED = "supported"
    REFUTED = "refuted"
    NOT_EXECUTED = "not_executed"
    INCONCLUSIVE = "inconclusive"


class BehaviorPredicate(BaseModel):
    """Objective predicate testing whether the player actually changed behavior."""

    model_config = ConfigDict(frozen=True)

    metric_key: str
    operator: Literal["le", "ge", "between", "delta_le"]
    target_low: float
    target_high: float | None = None
    baseline_value: float
    unit: str

    def is_satisfied(self, value: float) -> bool:
        """Return True when the measured metric meets the target change."""
        if self.operator == "le":
            return value <= self.target_low
        if self.operator == "ge":
            return value >= self.target_low
        if self.operator == "between":
            upper = self.target_high if self.target_high is not None else self.target_low
            return self.target_low <= value <= upper
        if self.operator == "delta_le":
            return (value - self.baseline_value) <= self.target_low
        raise ValueError(f"Unsupported predicate operator: {self.operator}")


class CoachingHypothesis(BaseModel):
    """Layer 5: Falsifiable hypothesis linking behavior predicates to expected time gain."""

    model_config = ConfigDict(frozen=True)

    hypothesis_id: str
    comparability_key: str
    segment_id: str
    attribution_id: str
    statement: str
    expected_gain_ms_low: float
    expected_gain_ms_high: float
    target_predicates: list[BehaviorPredicate] = Field(min_length=1)
    recommended_drill: str
    status: HypothesisStatus = HypothesisStatus.PROPOSED
    baseline_run_ids: list[str] = Field(min_length=1)
    followup_run_ids: list[str] = Field(default_factory=list)
    track_snapshot_id: str | None = None
    evaluation_summary: dict[str, float | int | str] = Field(default_factory=dict)
    provenance: Provenance


class CanonicalRun(BaseModel):
    """Complete canonical representation of a single gameplay run across layers 1-4."""

    run_id: str
    player_id: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    context: RunContext
    observations: list[RawObservation] = Field(min_length=2)
    events: list[NormalizedEvent] = Field(default_factory=list)
    decisions: list[InferredDecision] = Field(default_factory=list)
    outcome: RunOutcome
