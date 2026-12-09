export interface Provenance {
  source:
    | "game_telemetry"
    | "replay_file"
    | "map_geometry"
    | "manual_import"
    | "public_api"
    | "derived"
    | "inferred";
  adapter_id: string;
  adapter_version: string;
  confidence: number;
  evidence_refs: string[];
  note: string | null;
}

export interface PublicSourcePolicy {
  origin_url: string;
  retrieved_at: string;
  license_name: string;
  allowed_uses: string[];
  ml_training_allowed: boolean;
}

export interface RunSummaryDTO {
  run_id: string;
  player_id: string;
  created_at: string;
  comparability_key: string;
  game: string;
  map_or_seed: string;
  map_name: string | null;
  ruleset: string;
  patch: string | null;
  is_reference: boolean;
  total_time_ms: number;
  valid_run: boolean;
  completed: boolean;
  respawn_count: number;
  curation_status?: "active" | "excluded" | "deleting";
  inferred_wall_impact_count?: number;
  observation_count: number;
  event_count: number;
  decision_count: number;
  has_attributions: boolean;
  public_policy: PublicSourcePolicy | null;
}

export interface ComparabilityGroupDTO {
  comparability_key: string;
  game: string;
  map_or_seed: string;
  map_name: string | null;
  ruleset: string;
  patch: string | null;
  player_run_count: number;
  reference_run_count: number;
}

export interface RunContext {
  game: string;
  game_version: string;
  platform: string;
  category: string;
  ruleset: string;
  map_or_seed: string;
  map_name: string | null;
  difficulty: string | null;
  mod_state: string;
  patch: string | null;
  timing_method: string;
  is_reference: boolean;
  source_license: string | null;
  public_policy: PublicSourcePolicy | null;
}

export interface NormalizedEvent {
  event_id: string;
  run_id: string;
  t_start_ms: number;
  t_end_ms: number;
  s_start_m: number | null;
  s_end_m: number | null;
  event_type: string;
  attributes: Record<string, string | number | boolean>;
  provenance: Provenance;
}

export interface InferredDecision {
  decision_id: string;
  run_id: string;
  segment_id: string;
  t_start_ms: number;
  t_end_ms: number;
  s_start_m: number;
  s_end_m: number;
  decision_type: "braking_decision" | "line_decision" | "throttle_decision";
  label: string;
  parameters: Record<string, string | number>;
  provenance: Provenance;
}

export interface RunOutcome {
  run_id: string;
  total_time_ms: number;
  completed: boolean;
  respawn_count: number;
  valid_run: boolean;
  segment_outcomes: SegmentOutcome[];
}

export interface RunDetailDTO {
  run: RunSummaryDTO;
  context: RunContext;
  events: NormalizedEvent[];
  decisions: InferredDecision[];
  outcome: RunOutcome;
}

export interface RunListResponseDTO {
  runs: RunSummaryDTO[];
  comparability_groups: ComparabilityGroupDTO[];
}

export interface TrackSegment {
  segment_id: string;
  index: number;
  kind: "straight" | "corner" | "chicane";
  s_start_m: number;
  s_end_m: number;
  peak_curvature: number;
  turn_direction: "left" | "right" | "mixed" | "none";
  dominant_surface: string;
}

export interface SegmentOutcome {
  outcome_id: string;
  run_id: string;
  segment_id: string;
  segment_kind: string;
  s_start_m: number;
  s_end_m: number;
  elapsed_ms: number;
  entry_speed_kmh: number;
  min_speed_kmh: number;
  exit_speed_kmh: number;
  path_length_m: number;
  mean_abs_lateral_offset_m: number;
  incident_count: number;
  valid_segment: boolean;
  metrics: Record<string, number>;
  provenance: Provenance;
}

export interface RouteDivergenceInterval {
  s_start_m: number;
  s_end_m: number;
  t_start_ms: number;
  t_end_ms: number;
  max_radial_offset_m: number;
}

export interface ReferenceLineDTO {
  line_id: string;
  run_ids: string[];
  points_xz: [number, number][];
  speed_kmh: number[];
  total_time_ms: number;
}

export interface TrackCorridorDTO {
  map_or_seed: string;
  comparability_key: string;
  total_length_m: number;
  s_grid_m: number[];
  centerline_xz: [number, number][];
  left_boundary_xz: [number, number][];
  right_boundary_xz: [number, number][];
  surfaces: string[];
  valid_lines: ReferenceLineDTO[];
  segments: TrackSegment[];
  provenance: Provenance;
}

export interface AlignedSeriesDTO {
  run_id: string;
  matched_line_id: string;
  s_grid_m: number[];
  player_xz: [number, number][];
  cum_delta_ms: number[];
  speed_delta_kmh: number[];
  player_speed_kmh: number[];
  ref_speed_kmh: number[];
  lateral_offset_vs_track_m: number[];
  lateral_offset_vs_line_m: number[];
  pace_delta_ms_per_m: number[];
  steer: number[];
  throttle: number[];
  brake: number[];
  alignment_rms_error_m: number;
  covered_s_max_m: number;
  coverage_ratio: number;
  completed_track: boolean;
  route_divergences: RouteDivergenceInterval[];
}

export interface PerformanceAttribution {
  attribution_id: string;
  target_run_id: string;
  reference_run_ids: string[];
  comparability_key: string;
  segment_id: string;
  rank: number;
  support_label: "most_supported_explanation" | "plausible_alternative" | "low_confidence_signal";
  deficit_ms_low: number;
  deficit_ms_median: number;
  deficit_ms_high: number;
  onset_s_m: number;
  onset_offset_before_segment_m: number;
  primary_factor: string;
  alternative_factors: string[];
  sample_size_refs: number;
  sample_size_player_history: number;
  evidence_metrics: Record<string, number>;
  explanation_summary: string;
  provenance: Provenance;
}

export interface BehaviorPredicate {
  metric_key: string;
  operator: "le" | "ge" | "between" | "delta_le";
  target_low: number;
  target_high: number | null;
  baseline_value: number;
  unit: string;
}

export type HypothesisStatus =
  | "proposed"
  | "testing"
  | "supported"
  | "refuted"
  | "not_executed"
  | "inconclusive";

export interface CoachingHypothesis {
  hypothesis_id: string;
  comparability_key: string;
  segment_id: string;
  attribution_id: string;
  statement: string;
  expected_gain_ms_low: number;
  expected_gain_ms_high: number;
  target_predicates: BehaviorPredicate[];
  recommended_drill: string;
  status: HypothesisStatus;
  baseline_run_ids: string[];
  followup_run_ids: string[];
  track_snapshot_id: string | null;
  evaluation_summary: Record<string, number | string | boolean>;
  provenance: Provenance;
}

export interface TrainingDrill {
  priority: number;
  segment_id: string;
  focus_factor: string;
  target_metrics: string[];
  estimated_gain_ms_range: [number, number];
  instruction: string;
}

export interface CoachingReport {
  report_id: string;
  player_run_id: string;
  reference_run_ids: string[];
  comparability_key: string;
  total_deficit_ms: number;
  attributions: PerformanceAttribution[];
  hypotheses: CoachingHypothesis[];
  training_plan: TrainingDrill[];
  summary_markdown: string;
}

export interface RunProjectionDTO {
  run: RunSummaryDTO;
  track: TrackCorridorDTO | null;
  aligned: AlignedSeriesDTO | null;
  segment_outcomes: SegmentOutcome[];
  attributions: PerformanceAttribution[];
  hypotheses: CoachingHypothesis[];
  report: CoachingReport | null;
}

export interface AnalysisResultDTO {
  report: CoachingReport;
  attributions: PerformanceAttribution[];
  hypotheses: CoachingHypothesis[];
  snapshot_id: string;
}

export interface SyntheticSeedResponseDTO {
  scenario: string;
  comparability_key: string;
  created_runs: RunSummaryDTO[];
  track_seeded: boolean;
}

export interface WeaknessItemDTO {
  key: string;
  segment_id: string;
  primary_factor: string;
  count: number;
  total_median_deficit_ms: number;
  latest_confidence: number;
}

export interface WeaknessSummaryDTO {
  player_id: string;
  comparability_key: string;
  items: WeaknessItemDTO[];
}

export interface ApiErrorBody {
  error: {
    code: string;
    message: string;
    details?: Record<string, unknown>;
  };
}

export interface HealthDTO {
  status: "ok";
  data_dir: string;
  spa_built: boolean;
  supported_games: string[];
}

export type WatchRole = "auto" | "player" | "reference";
export type ReceiptStatus = "pending_settle" | "ingested" | "duplicate" | "failed" | "ignored";
export type AnalysisStatus = "not_requested" | "analyzed" | "skipped_no_refs" | "failed";
export type WatcherMode = "embedded" | "external" | "disabled";
export type WatcherState = "running" | "paused" | "observer" | "disabled" | "error";

export interface WatchSourceDTO {
  source_id: string;
  root_path: string;
  label: string;
  role: WatchRole;
  recursive: boolean;
  enabled: boolean;
  auto_analyze: boolean;
  scan_existing: boolean;
  is_default_openplanet: boolean;
  exists_on_disk: boolean;
  created_at: string;
  updated_at: string;
}

export interface CreateWatchSourcePayload {
  root_path: string;
  label?: string;
  role?: WatchRole;
  recursive?: boolean;
  enabled?: boolean;
  auto_analyze?: boolean;
  scan_existing?: boolean;
}

export interface UpdateWatchSourcePayload {
  label?: string;
  role?: WatchRole;
  recursive?: boolean;
  enabled?: boolean;
  auto_analyze?: boolean;
  scan_existing?: boolean;
}

export interface IngestReceiptDTO {
  source_path: string;
  filename: string;
  source_id: string;
  status: ReceiptStatus;
  run_id: string | null;
  duplicate_of_path: string | null;
  is_reference: boolean | null;
  analysis_status: AnalysisStatus;
  attempt_count: number;
  last_error: string | null;
  source_missing: boolean;
  first_seen_at: string;
  updated_at: string;
}

export interface WatcherStatusDTO {
  mode: WatcherMode;
  state: WatcherState;
  owner_pid: number | null;
  revision: number;
  last_scan_at: string | null;
  last_error: string | null;
  active_pending_count: number;
  counts_by_status: Record<string, number>;
  openplanet_default_dir: string;
  openplanet_default_exists: boolean;
  openplanet_default_registered: boolean;
  sources: WatchSourceDTO[];
  recent_receipts: IngestReceiptDTO[];
}

export interface RetryReceiptsResponseDTO {
  requeued_paths: string[];
  watcher_mode: WatcherMode;
}

export interface RescanResponseDTO {
  triggered: boolean;
  watcher_mode: WatcherMode;
}

export interface MapOverlayPin {
  comparability_key: string;
  hypothesis_id: string | null;
  updated_at: string;
}

export interface OverlayPrefs {
  lookahead_m: number;
  flash_duration_s: number;
  respawn_deviation_m: number;
  sample_step_m: number;
  pinned_by_map: Record<string, MapOverlayPin>;
}

export interface OverlayCenterlinePoint {
  s_m: number;
  x: number;
  y: number;
  z: number;
  nx: number;
  nz: number;
  corridor_half_width_m: number;
  ref_t_ms: number;
  ref_speed_kmh: number;
  ref_x: number;
  ref_z: number;
  ref_lateral_offset_m: number;
}

export interface OverlaySegmentSummary {
  segment_id: string;
  index: number;
  kind: "straight" | "corner" | "chicane";
  s_start_m: number;
  s_end_m: number;
  ref_elapsed_ms: number;
  dominant_surface: string;
}

export interface OverlayPredicateTarget {
  metric_key: string;
  operator: "le" | "ge" | "between" | "delta_le";
  target_low: number;
  target_high: number | null;
  baseline_value: number;
  unit: string;
  live_supported: boolean;
}

export interface OverlayCueTarget {
  hypothesis_id: string;
  attribution_id: string;
  priority: number;
  segment_id: string;
  s_start_m: number;
  s_end_m: number;
  onset_s_m: number;
  cue_start_m: number;
  short_drill: string;
  statement: string;
  status: string;
  primary_metric_key: string;
  predicates: OverlayPredicateTarget[];
  expected_gain_ms_low: number;
  expected_gain_ms_high: number;
  ref_elapsed_ms: number;
}

export interface OverlayBrief {
  brief_version: string;
  generated_at: string;
  map_uid: string;
  map_name: string | null;
  ruleset: string;
  comparability_key: string;
  total_length_m: number;
  sample_step_m: number;
  matched_line_id: string;
  valid_line_count: number;
  ref_total_time_ms: number;
  lookahead_m: number;
  flash_duration_s: number;
  respawn_deviation_m: number;
  pinned_hypothesis_id: string | null;
  track_points: OverlayCenterlinePoint[];
  segments: OverlaySegmentSummary[];
  cues: OverlayCueTarget[];
}

export interface OverlayFeedbackFlash {
  hypothesis_id: string;
  segment_id: string;
  verdict: "passed" | "missed" | "info";
  headline: string;
  detail: string;
  triggered_t_ms: number;
  expires_t_ms: number;
}

export interface OverlayFrameState {
  t_ms: number;
  mode: "prestart" | "racing" | "finished";
  s_m: number;
  speed_kmh: number;
  delta_ms: number | null;
  delta_speed_kmh: number | null;
  lateral_offset_vs_line_m: number | null;
  current_segment_id: string | null;
  active_cue: OverlayCueTarget | null;
  flash: OverlayFeedbackFlash | null;
  respawn_resets: number;
}

export interface OverlayPreviewDTO {
  run_id: string;
  brief: OverlayBrief;
  frames: OverlayFrameState[];
}

export interface OverlayPinPayload {
  map_uid: string;
  comparability_key?: string | null;
  hypothesis_id?: string | null;
  clear?: boolean;
}

export type NarrationScope = "run_debrief" | "hypothesis_verify";

export type NarrationStatus =
  | "queued"
  | "running"
  | "ready"
  | "fallback"
  | "unavailable"
  | "failed";

export type EndpointProbeStatus =
  | "ready"
  | "model_not_configured"
  | "model_unavailable"
  | "endpoint_offline"
  | "remote_rejected";

export interface GroundingReport {
  passed: boolean;
  violations: string[];
  repair_attempted: boolean;
  fallback_used: boolean;
  fallback_reason: string | null;
}

export interface RunDebriefActionCue {
  segment_id: string;
  hypothesis_id: string | null;
  attribution_id: string | null;
  action: string;
  target_summary: string;
}

export interface RunDebriefStructuredOutput {
  headline: string;
  causal_summary: string;
  priority_actions: RunDebriefActionCue[];
  alternative_caveat: string | null;
  confidence_note: string;
}

export interface HypothesisVerifyStructuredOutput {
  headline: string;
  verdict_explanation: string;
  evidence_breakdown: string;
  next_step: string;
  caveat: string | null;
}

export interface NarrationRecord {
  narration_id: string;
  scope: NarrationScope;
  target_id: string;
  comparability_key: string;
  input_hash: string;
  prompt_version: string;
  validator_version: string;
  model_id: string;
  base_url: string;
  status: NarrationStatus;
  is_stale: boolean;
  structured_output:
    | RunDebriefStructuredOutput
    | HypothesisVerifyStructuredOutput
    | Record<string, unknown>
    | null;
  rendered_markdown: string;
  deterministic_markdown: string;
  grounding: GroundingReport | null;
  latency_ms: number | null;
  error_code: string | null;
  error_message: string | null;
  attempt_count: number;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export interface NarratorStatusDTO {
  provider: "openai_compatible";
  base_url: string;
  allow_remote: boolean;
  endpoint_reachable: boolean;
  model_configured: boolean;
  model_id: string | null;
  model_available: boolean;
  available_models: string[];
  status_code: EndpointProbeStatus;
  detail: string;
  timeout_s: number;
  max_context_tokens: number;
  max_output_tokens: number;
  temperature: number;
  queued_count: number;
  running_count: number;
  worker_active: boolean;
}

export interface NarratorConfigUpdatePayload {
  base_url?: string;
  model?: string | null;
  allow_remote?: boolean;
  timeout_s?: number;
  max_context_tokens?: number;
  max_output_tokens?: number;
  temperature?: number;
}

export interface NarrateRequestPayload {
  model?: string | null;
  base_url?: string | null;
  allow_remote?: boolean | null;
  force?: boolean;
}
