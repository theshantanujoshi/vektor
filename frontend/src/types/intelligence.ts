export interface IntelligenceStatusDTO {
  ollama_status: string;
  ollama_model: string | null;
  capture_active: boolean;
  worker_busy: boolean;
  indexing_revision: number;
  indexed_runs: number;
  trainable_runs: number;
  active_insights_count: number;
  trained_models_count: number;
  readiness_progress: { anomaly_runs_collected: number; anomaly_runs_required: number; supervised_runs_collected: number; supervised_runs_required: number };
  detail: string;
}
export interface ChartPointDTO { x: number | string; y: number; low?: number | null; high?: number | null; label?: string | null }
export interface ChartSeriesDTO { name: string; color?: string | null; points: ChartPointDTO[] }
export interface ChartSpecDTO { chart_id: string; title: string; kind: "line" | "scatter" | "bar" | "band"; x_label: string; y_label: string; series: ChartSeriesDTO[] }
export interface EvidenceCitationDTO { kind: "run" | "segment" | "hypothesis" | "insight" | "anomaly" | "sql"; id: string; label: string; detail?: string | null }
export interface DeepLinkActionDTO { label: string; action: "open_lap" | "focus_segment" | "hover_s" | "open_section"; run_id?: string | null; segment_id?: string | null; s_m?: number | null; section?: string | null }
export interface AssistantMessageDTO { message_id: string; role: "user" | "assistant"; content: string; created_at: string; charts: ChartSpecDTO[]; citations: EvidenceCitationDTO[]; actions: DeepLinkActionDTO[]; confidence_note?: string | null; evidence_type?: string | null }
export interface AssistantWorkspaceContext { active_section: string; selected_comp_key: string | null; selected_run_id: string | null; selected_segment_id: string | null; hovered_s_m: number | null; practice_session_id: string | null }
export interface AssistantChatResponseDTO { conversation_id: string; message: AssistantMessageDTO; degraded: boolean; ollama_used: boolean }
export interface ConversationSummaryDTO { conversation_id: string; title: string; player_id: string; comparability_key: string | null; created_at: string; updated_at: string; message_count: number }
export interface ConversationDetailDTO { conversation: ConversationSummaryDTO; messages: AssistantMessageDTO[] }
export interface IntelInsightDTO { insight_id: string; kind: string; comparability_key: string | null; player_id: string | null; segment_id: string | null; evidence_type: string; title: string; summary: string; metrics: Record<string, unknown>; supporting_run_ids: string[]; uncertainty: Record<string, unknown>; model_version: string; created_at: string; stale: boolean }
export interface IntelAnomalyDTO { anomaly_id: string; run_id: string; segment_id: string | null; comparability_key: string; player_id: string; detector: string; score: number; threshold: number; is_anomaly: boolean; false_wall_impact_flag: boolean; contributors: Record<string, number>; model_version: string; created_at: string; stale: boolean }
export interface IntelBaselineDTO { baseline_id: string; comparability_key: string; player_id: string | null; segment_id: string | null; metric_key: string; sample_count: number; median_val: number; mad_val: number; iqr_val: number; q25_val: number; q75_val: number; model_version: string; updated_at: string; stale: boolean }
export interface IntelModelDTO { model_id: string; model_kind: string; comparability_key: string | null; player_id: string | null; version: string; training_manifest_sha256: string; training_run_count: number; non_ml_count: number; cv_metrics: Record<string, unknown>; drift_metrics: Record<string, unknown>; stale: boolean; invalidated_reason: string | null; trained_at: string }
export interface IntelligenceInsightsDTO { insights: IntelInsightDTO[]; anomalies: IntelAnomalyDTO[]; baselines: IntelBaselineDTO[]; models: IntelModelDTO[] }
export interface IntelligenceRetrainDTO { scheduled: boolean; capture_blocked: boolean; models_trained: number; insights_generated: number; detail: string }
