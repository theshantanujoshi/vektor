"""Versioned analytical storage and typed query contracts."""

from __future__ import annotations

import sqlite3
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ALLOWED_ANALYTICAL_VIEWS = frozenset(
    {
        "v_active_runs",
        "v_active_segments",
        "v_trainable_runs",
        "v_active_hypotheses",
        "v_active_insights",
        "v_active_anomalies",
    }
)


class IndexReport(BaseModel):
    indexed_runs: int = 0
    unchanged_runs: int = 0
    skipped_runs: int = 0
    deleted_runs: int = 0
    indexed_segments: int = 0
    errors: list[str] = Field(default_factory=list)


class AnalyticalQueryPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: Literal[
        "query_metrics",
        "compute_trend_and_consistency",
        "compute_variable_associations",
        "retrieve_ml_insights",
        "compare_runs",
    ]
    view: str = "v_active_runs"
    metrics: list[str] = Field(default_factory=lambda: ["total_time_ms"])
    filters: dict[str, str | int | float | bool | list[str]] = Field(default_factory=dict)
    group_by: list[str] = Field(default_factory=list)
    aggregate: Literal["avg", "min", "max", "sum", "count"] | None = None
    order_by: str | None = None
    descending: bool = False
    limit: int = Field(default=250, ge=1, le=250)
    run_ids: list[str] = Field(default_factory=list)
    variables: list[str] = Field(default_factory=list)
    method: Literal["spearman", "pearson"] = "spearman"
    window: int = Field(default=5, ge=2, le=250)


class AnalyticalQueryResult(BaseModel):
    operation: str
    rows: list[dict[str, Any]] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)
    evidence_type: str = "descriptive_statistics"
    disclaimer: str | None = None
    supporting_run_ids: list[str] = Field(default_factory=list)


class SqlQueryResult(BaseModel):
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    elapsed_ms: float = 0


_TABLES = {
    "intel_meta": "key TEXT PRIMARY KEY, value TEXT NOT NULL",
    "intel_runs": """run_id TEXT PRIMARY KEY, source_digest TEXT NOT NULL,
        player_id TEXT NOT NULL, comparability_key TEXT NOT NULL, game TEXT NOT NULL,
        ruleset TEXT NOT NULL, map_or_seed TEXT NOT NULL, map_name TEXT,
        is_reference INTEGER NOT NULL, created_at TEXT NOT NULL, total_time_ms REAL NOT NULL,
        completed INTEGER NOT NULL, respawn_count INTEGER NOT NULL, valid_run INTEGER NOT NULL,
        inferred_wall_impact_count INTEGER NOT NULL, curation_status TEXT NOT NULL,
        deleted_flag INTEGER NOT NULL DEFAULT 0, session_id TEXT, session_title TEXT,
        ml_training_allowed INTEGER NOT NULL, alignment_rms_error_m REAL, matched_line_id TEXT,
        peak_speed_kmh REAL, max_decel_mps2 REAL, full_throttle_pct REAL, brake_pct REAL,
        mean_slip_all REAL, sample_count INTEGER NOT NULL""",
    "intel_segments": """id TEXT PRIMARY KEY, run_id TEXT NOT NULL, segment_id TEXT NOT NULL,
        segment_kind TEXT NOT NULL, dominant_surface TEXT, s_start_m REAL NOT NULL,
        s_end_m REAL NOT NULL, elapsed_ms REAL NOT NULL, entry_speed_kmh REAL NOT NULL,
        min_speed_kmh REAL NOT NULL, exit_speed_kmh REAL NOT NULL, path_length_m REAL NOT NULL,
        mean_abs_lateral_offset_m REAL NOT NULL, apex_abs_lateral_offset_m REAL,
        brake_duration_ms REAL, brake_overlap_ms REAL, brake_onset_rel_m REAL,
        throttle_ratio REAL, steer_reversal_rate REAL, mean_slip REAL,
        incident_count INTEGER NOT NULL,
        valid_segment INTEGER NOT NULL, cum_delta_at_seg_end_ms REAL, primary_factor TEXT,
        deficit_ms_median REAL""",
    "intel_hypotheses": """hypothesis_id TEXT PRIMARY KEY, comparability_key TEXT NOT NULL,
        segment_id TEXT NOT NULL, attribution_id TEXT NOT NULL, statement TEXT NOT NULL,
        status TEXT NOT NULL, expected_gain_ms_low REAL NOT NULL,
        expected_gain_ms_high REAL NOT NULL,
        baseline_run_ids_json TEXT NOT NULL, followup_run_ids_json TEXT NOT NULL,
        deleted_flag INTEGER NOT NULL DEFAULT 0""",
    "intel_insights": """insight_id TEXT PRIMARY KEY, kind TEXT NOT NULL, comparability_key TEXT,
        player_id TEXT, segment_id TEXT, evidence_type TEXT NOT NULL, title TEXT NOT NULL,
        summary TEXT NOT NULL, metrics_json TEXT NOT NULL, supporting_run_ids_json TEXT NOT NULL,
        uncertainty_json TEXT NOT NULL, model_version TEXT NOT NULL, created_at TEXT NOT NULL,
        stale INTEGER NOT NULL DEFAULT 0""",
    "intel_anomalies": """anomaly_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, segment_id TEXT,
        comparability_key TEXT NOT NULL, player_id TEXT NOT NULL, detector TEXT NOT NULL,
        score REAL NOT NULL, threshold REAL NOT NULL, is_anomaly INTEGER NOT NULL,
        false_wall_impact_flag INTEGER NOT NULL DEFAULT 0, contributors_json TEXT NOT NULL,
        model_version TEXT NOT NULL, created_at TEXT NOT NULL, stale INTEGER NOT NULL DEFAULT 0""",
    "intel_baselines": """baseline_id TEXT PRIMARY KEY, comparability_key TEXT NOT NULL,
        player_id TEXT, segment_id TEXT, metric_key TEXT NOT NULL, sample_count INTEGER NOT NULL,
        median_val REAL NOT NULL, mad_val REAL NOT NULL, iqr_val REAL NOT NULL,
        q25_val REAL NOT NULL, q75_val REAL NOT NULL, model_version TEXT NOT NULL,
        updated_at TEXT NOT NULL, stale INTEGER NOT NULL DEFAULT 0""",
    "intel_models": """model_id TEXT PRIMARY KEY, model_kind TEXT NOT NULL, comparability_key TEXT,
        player_id TEXT, version TEXT NOT NULL, artifact_path TEXT, artifact_sha256 TEXT,
        training_manifest_sha256 TEXT NOT NULL, training_run_ids_json TEXT NOT NULL,
        non_ml_count INTEGER NOT NULL DEFAULT 0, cv_metrics_json TEXT NOT NULL,
        drift_metrics_json TEXT NOT NULL, stale INTEGER NOT NULL DEFAULT 0,
        invalidated_reason TEXT, trained_at TEXT NOT NULL""",
    "intel_conversations": """conversation_id TEXT PRIMARY KEY, title TEXT NOT NULL,
        player_id TEXT NOT NULL, comparability_key TEXT, created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL, compacted_summary TEXT,
        deleted_flag INTEGER NOT NULL DEFAULT 0""",
    "intel_messages": """message_id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL,
        role TEXT NOT NULL, content TEXT NOT NULL, blocks_json TEXT NOT NULL,
        citations_json TEXT NOT NULL, target_refs_json TEXT NOT NULL, created_at TEXT NOT NULL""",
}


def ensure_intelligence_schema(conn: sqlite3.Connection) -> None:
    """Create schema without executescript's implicit commit of caller transactions.

    WAL is configured only outside a transaction; callers may safely invoke this
    inside an existing BEGIN IMMEDIATE transaction.
    """
    if not conn.in_transaction:
        conn.execute("PRAGMA journal_mode=WAL")
    for name, columns in _TABLES.items():
        conn.execute(f"CREATE TABLE IF NOT EXISTS {name} ({columns})")
    views = {
        "v_active_runs": """SELECT * FROM intel_runs
            WHERE curation_status='active' AND deleted_flag=0""",
        "v_trainable_runs": """SELECT * FROM v_active_runs
            WHERE is_reference=0 AND ml_training_allowed=1""",
        "v_active_segments": """SELECT s.*, r.comparability_key, r.player_id, r.created_at,
            r.session_id, r.session_title, r.ml_training_allowed
            FROM intel_segments s JOIN v_active_runs r
            ON r.run_id=s.run_id""",
        "v_active_hypotheses": """SELECT h.* FROM intel_hypotheses h WHERE deleted_flag=0
            AND NOT EXISTS (SELECT 1 FROM json_each(h.baseline_run_ids_json) j
                WHERE NOT EXISTS (SELECT 1 FROM v_active_runs r WHERE r.run_id=j.value))
            AND NOT EXISTS (SELECT 1 FROM json_each(h.followup_run_ids_json) j
                WHERE NOT EXISTS (SELECT 1 FROM v_active_runs r WHERE r.run_id=j.value))""",
        "v_active_insights": """SELECT i.* FROM intel_insights i WHERE stale=0
            AND json_array_length(i.supporting_run_ids_json)>0
            AND NOT EXISTS (SELECT 1 FROM json_each(i.supporting_run_ids_json) j
                WHERE NOT EXISTS (SELECT 1 FROM v_trainable_runs r WHERE r.run_id=j.value))""",
        "v_active_anomalies": """SELECT a.* FROM intel_anomalies a JOIN v_trainable_runs r
            ON r.run_id=a.run_id WHERE a.stale=0""",
    }
    for name, query in views.items():
        conn.execute(f"CREATE VIEW IF NOT EXISTS {name} AS {query}")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_intel_segments_run ON intel_segments(run_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_intel_runs_comp ON intel_runs(comparability_key)")
    conn.execute("INSERT OR IGNORE INTO intel_meta VALUES ('schema_version', '1')")
