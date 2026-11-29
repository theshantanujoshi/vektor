"""Pydantic v2 contracts and version constants for the M3 local LLM coaching narrator."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

PROMPT_VERSION = "m3.v1"
VALIDATOR_VERSION = "m3.v1"

NarrationScope = Literal["run_debrief", "hypothesis_verify"]
NarrationStatus = Literal["queued", "running", "ready", "fallback", "unavailable", "failed"]
EndpointProbeStatus = Literal[
    "ready",
    "model_not_configured",
    "model_unavailable",
    "endpoint_offline",
    "remote_rejected",
]


class NarratorPrefs(BaseModel):
    """Persisted user configuration for the local narrator (~/.vektor/narrator_prefs.json)."""

    model_config = ConfigDict(frozen=True)

    provider: Literal["openai_compatible"] = "openai_compatible"
    base_url: str = "http://127.0.0.1:11434/v1"
    model: str | None = None
    allow_remote: bool = False
    timeout_s: float = Field(default=45.0, ge=1.0, le=300.0)
    max_context_tokens: int = Field(default=3072, ge=512, le=32768)
    max_output_tokens: int = Field(default=768, ge=128, le=4096)
    temperature: float = Field(default=0.2, ge=0.0, le=1.0)


class NarratorConfig(NarratorPrefs):
    """Effective runtime narrator config after layering prefs, VEKTOR_LLM_* env, and overrides."""

    api_key: str | None = None


class NarratorEndpointStatus(BaseModel):
    """Live diagnostic status of the configured OpenAI-compatible local endpoint."""

    model_config = ConfigDict(frozen=True)

    provider: Literal["openai_compatible"] = "openai_compatible"
    base_url: str
    allow_remote: bool
    endpoint_reachable: bool
    model_configured: bool
    model_id: str | None = None
    model_available: bool
    available_models: list[str] = Field(default_factory=list)
    status_code: EndpointProbeStatus
    detail: str
    timeout_s: float
    max_context_tokens: int
    max_output_tokens: int
    temperature: float


class PredicatePayload(BaseModel):
    """Compact deterministic behavior predicate in canonical narrator input."""

    model_config = ConfigDict(frozen=True)

    metric_key: str
    operator: Literal["le", "ge", "between", "delta_le"]
    target_low: float
    target_high: float | None = None
    baseline_value: float
    unit: str


class AttributionEvidencePayload(BaseModel):
    """Compact scalar summary of one ranked PerformanceAttribution."""

    model_config = ConfigDict(frozen=True)

    attribution_id: str
    segment_id: str
    rank: int
    support_label: str
    primary_factor: str
    alternative_factors: list[str] = Field(default_factory=list)
    deficit_ms_low: float
    deficit_ms_median: float
    deficit_ms_high: float
    onset_s_m: float
    onset_offset_before_segment_m: float
    carryover_ms: float | None = None
    intrinsic_ms: float | None = None
    evidence_metrics: dict[str, float] = Field(default_factory=dict)
    explanation_summary: str


class HypothesisSummaryPayload(BaseModel):
    """Compact summary of a CoachingHypothesis linked to an analyzed run."""

    model_config = ConfigDict(frozen=True)

    hypothesis_id: str
    segment_id: str
    attribution_id: str
    status: str
    expected_gain_ms_low: float
    expected_gain_ms_high: float
    target_predicates: list[PredicatePayload]
    recommended_drill: str
    statement: str


class DrillPayload(BaseModel):
    """Prioritized deterministic drill summary."""

    model_config = ConfigDict(frozen=True)

    priority: int
    segment_id: str
    focus_factor: str
    estimated_gain_ms_low: float
    estimated_gain_ms_high: float
    instruction: str


class RunDebriefPayload(BaseModel):
    """Canonical compact deterministic evidence bundle for post-run coaching narration."""

    model_config = ConfigDict(frozen=True)

    schema_version: str = "m3_run_debrief_v1"
    run_id: str
    comparability_key: str
    game: str
    map_or_seed: str
    map_name: str | None = None
    ruleset: str
    matched_line_id: str | None = None
    player_total_time_ms: float
    ref_median_time_ms: float
    total_deficit_ms: float
    has_public_reference: bool = False
    attributions: list[AttributionEvidencePayload]
    hypotheses: list[HypothesisSummaryPayload] = Field(default_factory=list)
    drills: list[DrillPayload] = Field(default_factory=list)
    deterministic_summary_markdown: str


class HypothesisVerifyPayload(BaseModel):
    """Canonical compact deterministic evidence bundle for hypothesis outcome narration."""

    model_config = ConfigDict(frozen=True)

    schema_version: str = "m3_hypothesis_verify_v1"
    hypothesis_id: str
    comparability_key: str
    segment_id: str
    attribution_id: str
    status: str
    statement: str
    recommended_drill: str
    expected_gain_ms_low: float
    expected_gain_ms_high: float
    target_predicates: list[PredicatePayload]
    baseline_run_ids: list[str]
    followup_run_ids: list[str] = Field(default_factory=list)
    evaluation_summary: dict[str, float | int | str | bool] = Field(default_factory=dict)
    baseline_runs: int | None = None
    followup_valid_runs: int | None = None
    followup_invalid_runs: int | None = None
    adhered_runs: int | None = None
    non_adhered_runs: int | None = None
    baseline_median_ms: float | None = None
    observed_effect_ms: float | None = None
    baseline_noise_95_ms: float | None = None
    minimum_practical_effect_ms: float | None = None
    required_threshold_ms: float | None = None
    noise_source: str | None = None
    exit_speed_preserved: bool | None = None
    adhered_exit_speed_kmh: float | None = None
    baseline_exit_speed_kmh: float | None = None


class ActionCueOutput(BaseModel):
    """Single actionable cue grounded to deterministic segment/hypothesis/attribution IDs."""

    model_config = ConfigDict(frozen=True)

    segment_id: str = Field(min_length=1, max_length=120)
    hypothesis_id: str | None = Field(default=None, max_length=160)
    attribution_id: str | None = Field(default=None, max_length=160)
    action: str = Field(min_length=8, max_length=280)
    target_summary: str = Field(min_length=4, max_length=220)


class RunDebriefOutput(BaseModel):
    """Strict structured JSON schema expected from local LLM for run_debrief."""

    model_config = ConfigDict(frozen=True)

    headline: str = Field(min_length=8, max_length=240)
    causal_summary: str = Field(min_length=16, max_length=900)
    priority_actions: list[ActionCueOutput] = Field(min_length=1, max_length=4)
    alternative_caveat: str | None = Field(default=None, max_length=450)
    confidence_note: str = Field(min_length=8, max_length=360)


class HypothesisVerifyOutput(BaseModel):
    """Strict structured JSON schema expected from local LLM for hypothesis_verify."""

    model_config = ConfigDict(frozen=True)

    headline: str = Field(min_length=8, max_length=240)
    verdict_explanation: str = Field(min_length=16, max_length=700)
    evidence_breakdown: str = Field(min_length=16, max_length=700)
    next_step: str = Field(min_length=8, max_length=400)
    caveat: str | None = Field(default=None, max_length=360)


class GroundingReport(BaseModel):
    """Deterministic post-generation validation report attached to every attempt."""

    model_config = ConfigDict(frozen=True)

    passed: bool
    violations: list[str] = Field(default_factory=list)
    repair_attempted: bool = False
    fallback_used: bool = False
    fallback_reason: str | None = None


class NarrationRecord(BaseModel):
    """Persisted M3 narration job and result record stored in ~/.vektor/narrator.db."""

    model_config = ConfigDict(frozen=True)

    narration_id: str
    scope: NarrationScope
    target_id: str
    comparability_key: str
    input_hash: str
    prompt_version: str
    validator_version: str
    model_id: str
    base_url: str
    status: NarrationStatus
    is_stale: bool = False
    structured_output: dict[str, Any] | None = None
    rendered_markdown: str = ""
    deterministic_markdown: str = ""
    grounding: GroundingReport | None = None
    latency_ms: float | None = None
    error_code: str | None = None
    error_message: str | None = None
    attempt_count: int = 0
    created_at: str
    updated_at: str
    completed_at: str | None = None
