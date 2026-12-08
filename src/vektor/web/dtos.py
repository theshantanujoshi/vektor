"""Pydantic v2 request, response, and error DTOs for the vektor M2-A FastAPI boundary."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from vektor.alignment.segments import TrackSegment
from vektor.alignment.spatial import RouteDivergenceInterval
from vektor.coaching.composer import CoachingReport
from vektor.core.schema import (
    BehaviorPredicate,
    CoachingHypothesis,
    HypothesisStatus,
    InferredDecision,
    NormalizedEvent,
    PerformanceAttribution,
    Provenance,
    PublicSourcePolicy,
    RunContext,
    RunOutcome,
    SegmentOutcome,
)
from vektor.narrator.models import NarratorEndpointStatus
from vektor.overlay.models import OverlayBrief, OverlayFrameState

SummaryScalar = Annotated[bool, Field(strict=True)] | int | float | str


class HypothesisViewDTO(BaseModel):
    """API-projected CoachingHypothesis preserving strict boolean summary flags."""

    model_config = ConfigDict(frozen=True)

    hypothesis_id: str
    comparability_key: str
    segment_id: str
    attribution_id: str
    statement: str
    expected_gain_ms_low: float
    expected_gain_ms_high: float
    target_predicates: list[BehaviorPredicate]
    recommended_drill: str
    status: HypothesisStatus
    baseline_run_ids: list[str]
    followup_run_ids: list[str] = Field(default_factory=list)
    track_snapshot_id: str | None = None
    evaluation_summary: dict[str, SummaryScalar] = Field(default_factory=dict)
    provenance: Provenance

    @classmethod
    def from_m1(cls, hyp: CoachingHypothesis) -> HypothesisViewDTO:
        """Convert an M1 CoachingHypothesis while restoring boolean summary flags."""
        raw_summary = dict(hyp.evaluation_summary)
        for bool_key in ("exit_speed_preserved",):
            if bool_key in raw_summary:
                raw_summary[bool_key] = bool(raw_summary[bool_key])
        return cls(
            hypothesis_id=hyp.hypothesis_id,
            comparability_key=hyp.comparability_key,
            segment_id=hyp.segment_id,
            attribution_id=hyp.attribution_id,
            statement=hyp.statement,
            expected_gain_ms_low=hyp.expected_gain_ms_low,
            expected_gain_ms_high=hyp.expected_gain_ms_high,
            target_predicates=hyp.target_predicates,
            recommended_drill=hyp.recommended_drill,
            status=hyp.status,
            baseline_run_ids=hyp.baseline_run_ids,
            followup_run_ids=hyp.followup_run_ids,
            track_snapshot_id=hyp.track_snapshot_id,
            evaluation_summary=raw_summary,
            provenance=hyp.provenance,
        )


class ErrorDetail(BaseModel):
    """Structured error details returned inside ErrorEnvelope."""

    model_config = ConfigDict(frozen=True)

    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorEnvelope(BaseModel):
    """Unified error response payload across all /api/* routes."""

    model_config = ConfigDict(frozen=True)

    error: ErrorDetail


class HealthDTO(BaseModel):
    """Local server readiness and frontend build status."""

    model_config = ConfigDict(frozen=True)

    status: Literal["ok"] = "ok"
    data_dir: str
    spa_built: bool
    supported_games: list[str]


RunCurationStatus = Literal["active", "excluded", "deleting"]


class RunSummaryDTO(BaseModel):
    """Compact run summary for sidebar listings and intake responses."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    player_id: str
    created_at: datetime
    comparability_key: str
    game: str
    map_or_seed: str
    map_name: str | None = None
    ruleset: str
    patch: str | None = None
    is_reference: bool
    total_time_ms: float
    valid_run: bool
    completed: bool
    respawn_count: int
    curation_status: RunCurationStatus = "active"
    inferred_wall_impact_count: int = 0
    observation_count: int
    event_count: int
    decision_count: int
    has_attributions: bool
    public_policy: PublicSourcePolicy | None = None


class ComparabilityGroupDTO(BaseModel):
    """Summary counts for runs sharing a comparability_key."""

    model_config = ConfigDict(frozen=True)

    comparability_key: str
    game: str
    map_or_seed: str
    map_name: str | None = None
    ruleset: str
    patch: str | None = None
    player_run_count: int
    reference_run_count: int


class RunListResponseDTO(BaseModel):
    """Run inventory grouped by comparability context."""

    model_config = ConfigDict(frozen=True)

    runs: list[RunSummaryDTO]
    comparability_groups: list[ComparabilityGroupDTO]


class RunDetailDTO(BaseModel):
    """Detailed Layer 1-4 run metadata without multi-megabyte raw observation frames."""

    model_config = ConfigDict(frozen=True)

    run: RunSummaryDTO
    context: RunContext
    events: list[NormalizedEvent]
    decisions: list[InferredDecision]
    outcome: RunOutcome


SyntheticScenarioName = Literal[
    "baseline_suite",
    "ref_alt_line",
    "followup_complied",
    "followup_not_executed",
    "followup_refuted_line",
    "route_divergence",
]


class SyntheticSeedRequest(BaseModel):
    """Request to populate deterministic M1 synthetic scenarios for interactive UI testing."""

    scenario: SyntheticScenarioName = "baseline_suite"
    seed: int | None = None


class SyntheticSeedResponseDTO(BaseModel):
    """Created synthetic run summaries and target comparability key."""

    model_config = ConfigDict(frozen=True)

    scenario: str
    comparability_key: str
    created_runs: list[RunSummaryDTO]
    track_seeded: bool


class AnalyzeRequestDTO(BaseModel):
    """Optional reference run override when triggering M1 analysis."""

    reference_run_ids: list[str] | None = None


class AnalysisResultDTO(BaseModel):
    """Result returned by POST /api/runs/{run_id}/analyze."""

    model_config = ConfigDict(frozen=True)

    report: CoachingReport
    attributions: list[PerformanceAttribution]
    hypotheses: list[HypothesisViewDTO]
    snapshot_id: str


class VerifyRequestDTO(BaseModel):
    """Follow-up run IDs submitted to empirically verify a CoachingHypothesis."""

    followup_run_ids: list[str] = Field(min_length=1)


class ReferenceLineDTO(BaseModel):
    """2D XZ polyline and pace summary for a valid racing-line cluster."""

    model_config = ConfigDict(frozen=True)

    line_id: str
    run_ids: list[str]
    points_xz: list[tuple[float, float]]
    speed_kmh: list[float]
    total_time_ms: float


class TrackCorridorDTO(BaseModel):
    """Physical track corridor geometry separated from valid racing-line clusters."""

    model_config = ConfigDict(frozen=True)

    map_or_seed: str
    comparability_key: str
    total_length_m: float
    s_grid_m: list[float]
    centerline_xz: list[tuple[float, float]]
    left_boundary_xz: list[tuple[float, float]]
    right_boundary_xz: list[tuple[float, float]]
    surfaces: list[str]
    valid_lines: list[ReferenceLineDTO]
    segments: list[TrackSegment]
    provenance: Provenance


class AlignedSeriesDTO(BaseModel):
    """Spatially aligned telemetry traces and bounds projected from M1 AlignedTrajectory."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    matched_line_id: str
    s_grid_m: list[float]
    player_xz: list[tuple[float, float]]
    cum_delta_ms: list[float]
    speed_delta_kmh: list[float]
    player_speed_kmh: list[float]
    ref_speed_kmh: list[float]
    lateral_offset_vs_track_m: list[float]
    lateral_offset_vs_line_m: list[float]
    pace_delta_ms_per_m: list[float]
    steer: list[float]
    throttle: list[float]
    brake: list[float]
    alignment_rms_error_m: float
    covered_s_max_m: float
    coverage_ratio: float
    completed_track: bool
    route_divergences: list[RouteDivergenceInterval]


class RunProjectionDTO(BaseModel):
    """Read-only M2-A visualization projection uniting TrackGeometry, alignment, and Layer 5."""

    model_config = ConfigDict(frozen=True)

    run: RunSummaryDTO
    track: TrackCorridorDTO | None
    aligned: AlignedSeriesDTO | None
    segment_outcomes: list[SegmentOutcome]
    attributions: list[PerformanceAttribution]
    hypotheses: list[HypothesisViewDTO]
    report: CoachingReport | None


class WeaknessItemDTO(BaseModel):
    """Aggregated rank-1 weakness summary for a segment and attribution factor."""

    model_config = ConfigDict(frozen=True)

    key: str
    segment_id: str
    primary_factor: str
    count: int
    total_median_deficit_ms: float
    latest_confidence: float


class WeaknessSummaryDTO(BaseModel):
    """Recurring player weaknesses for a comparability context."""

    model_config = ConfigDict(frozen=True)

    player_id: str
    comparability_key: str
    items: list[WeaknessItemDTO]


WatchRoleLiteral = Literal["auto", "player", "reference"]
ReceiptStatusLiteral = Literal["pending_settle", "ingested", "duplicate", "failed", "ignored"]
AnalysisStatusLiteral = Literal["not_requested", "analyzed", "skipped_no_refs", "failed"]
WatcherModeLiteral = Literal["embedded", "external", "disabled"]
WatcherStateLiteral = Literal["running", "paused", "observer", "disabled", "error"]


class WatchSourceDTO(BaseModel):
    """Registered folder monitored by the M2-B telemetry watcher."""

    model_config = ConfigDict(frozen=True)

    source_id: str
    root_path: str
    label: str
    role: WatchRoleLiteral
    recursive: bool
    enabled: bool
    auto_analyze: bool
    scan_existing: bool
    is_default_openplanet: bool
    exists_on_disk: bool
    created_at: str
    updated_at: str


class CreateWatchSourceRequest(BaseModel):
    """Request body registering a directory for automatic telemetry watching."""

    root_path: str = Field(min_length=1)
    label: str | None = None
    role: WatchRoleLiteral = "auto"
    recursive: bool = True
    enabled: bool = True
    auto_analyze: bool = False
    scan_existing: bool = True


class UpdateWatchSourceRequest(BaseModel):
    """Partial update fields for an existing watched folder."""

    label: str | None = None
    role: WatchRoleLiteral | None = None
    recursive: bool | None = None
    enabled: bool | None = None
    auto_analyze: bool | None = None
    scan_existing: bool | None = None


class IngestReceiptDTO(BaseModel):
    """Operational receipt entry recording ingestion attempt, dedup, or failure state."""

    model_config = ConfigDict(frozen=True)

    source_path: str
    filename: str
    source_id: str
    status: ReceiptStatusLiteral
    run_id: str | None = None
    duplicate_of_path: str | None = None
    is_reference: bool | None = None
    analysis_status: AnalysisStatusLiteral
    attempt_count: int
    last_error: str | None = None
    source_missing: bool
    first_seen_at: str
    updated_at: str


class WatcherStatusDTO(BaseModel):
    """Unified live status, sources, and recent receipts returned by GET /api/watcher/status."""

    model_config = ConfigDict(frozen=True)

    mode: WatcherModeLiteral
    state: WatcherStateLiteral
    owner_pid: int | None = None
    revision: int
    last_scan_at: str | None = None
    last_error: str | None = None
    active_pending_count: int
    counts_by_status: dict[str, int]
    openplanet_default_dir: str
    openplanet_default_exists: bool
    openplanet_default_registered: bool
    sources: list[WatchSourceDTO]
    recent_receipts: list[IngestReceiptDTO]


class RetryReceiptsRequest(BaseModel):
    """Optional targeted list of source_paths to retry (defaults to all failed/ignored)."""

    source_paths: list[str] | None = None


class RetryReceiptsResponseDTO(BaseModel):
    """Result summary after resetting failed/ignored receipts back to pending."""

    model_config = ConfigDict(frozen=True)

    requeued_paths: list[str]
    watcher_mode: WatcherModeLiteral


class RescanResponseDTO(BaseModel):
    """Confirmation after requesting an immediate watcher reconciliation sweep."""

    model_config = ConfigDict(frozen=True)

    triggered: bool
    watcher_mode: WatcherModeLiteral


class OverlayPinRequestDTO(BaseModel):
    """Operator pin request binding a map_uid to a comparability context and optional cue."""

    map_uid: str
    comparability_key: str | None = None
    hypothesis_id: str | None = None
    clear: bool = False


class OverlayPreviewDTO(BaseModel):
    """Deterministic Python state-machine replay alongside its compiled OverlayBrief."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    brief: OverlayBrief
    frames: list[OverlayFrameState]


class NarrateRequestDTO(BaseModel):
    """Explicit M3 narration trigger request with optional per-call overrides."""

    model: str | None = None
    base_url: str | None = None
    allow_remote: bool | None = None
    force: bool = False


class NarratorConfigUpdateDTO(BaseModel):
    """Partial update payload persisted to ~/.vektor/narrator_prefs.json."""

    base_url: str | None = None
    model: str | None = None
    allow_remote: bool | None = None
    timeout_s: float | None = Field(default=None, ge=1.0, le=300.0)
    max_context_tokens: int | None = Field(default=None, ge=512, le=32768)
    max_output_tokens: int | None = Field(default=None, ge=128, le=4096)
    temperature: float | None = Field(default=None, ge=0.0, le=1.0)


class NarratorStatusDTO(NarratorEndpointStatus):
    """Live local narrator probe status combined with narrator.db worker queue metrics."""

    queued_count: int
    running_count: int
    worker_active: bool
