"""DDL for the versioned practice database."""

import sqlite3

_DDL = """
-- 1. Schema & Operational Metadata
CREATE TABLE IF NOT EXISTS practice_meta (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- 2. Practice Sessions (at most 1 open session per player + comparability context)
CREATE TABLE IF NOT EXISTS practice_sessions (
    session_id TEXT PRIMARY KEY,
    player_id TEXT NOT NULL,
    comparability_key TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'closed')),
    source TEXT NOT NULL DEFAULT 'manual'
        CHECK (source IN ('manual', 'auto_grouped', 'split', 'backfill')),
    started_at TEXT NOT NULL,
    ended_at TEXT,
    notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_player_comp_status
    ON practice_sessions(player_id, comparability_key, status, started_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_sessions_single_open_per_context
    ON practice_sessions(player_id, comparability_key)
    WHERE status = 'open';

-- 3. Session Run Membership (1:N session -> runs; run_id belongs to <= 1 session)
CREATE TABLE IF NOT EXISTS session_runs (
    run_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES practice_sessions(session_id) ON DELETE CASCADE,
    comparability_key TEXT NOT NULL,
    assigned_by TEXT NOT NULL DEFAULT 'manual'
        CHECK (assigned_by IN ('manual', 'auto', 'split', 'backfill', 'cancel_restore')),
    assigned_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_session_runs_session_assigned
    ON session_runs(session_id, assigned_at ASC, run_id ASC);

-- 4. Multi-Session Hypothesis Cohorts & Cross-DB Sync State
CREATE TABLE IF NOT EXISTS hypothesis_cohorts (
    hypothesis_id TEXT PRIMARY KEY,
    comparability_key TEXT NOT NULL,
    status_sync TEXT NOT NULL DEFAULT 'in_sync'
        CHECK (status_sync IN (
            'in_sync', 'pending_testing', 'pending_verification',
            'verdict_saved', 'ambiguous_verdict'
        )),
    pre_verify_status TEXT CHECK (
        pre_verify_status IS NULL
        OR pre_verify_status IN ('proposed', 'testing', 'not_executed', 'inconclusive')
    ),
    verification_nonce TEXT,
    verification_followup_ids_json TEXT NOT NULL DEFAULT '[]',
    expected_verdict_status TEXT,
    observed_terminal_status TEXT,
    target_status TEXT,
    focus_session_id TEXT REFERENCES practice_sessions(session_id) ON DELETE SET NULL,
    focused_map_uid TEXT,
    started_testing_at TEXT,
    last_verified_at TEXT,
    completed_at TEXT,
    acknowledged_at TEXT,
    acknowledge_note TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cohorts_sync_state
    ON hypothesis_cohorts(status_sync)
    WHERE status_sync != 'in_sync';
CREATE INDEX IF NOT EXISTS idx_cohorts_comp
    ON hypothesis_cohorts(comparability_key, updated_at DESC);

-- 5. Cohort <-> Session Association
CREATE TABLE IF NOT EXISTS hypothesis_cohort_sessions (
    hypothesis_id TEXT NOT NULL REFERENCES hypothesis_cohorts(hypothesis_id) ON DELETE CASCADE,
    session_id TEXT NOT NULL REFERENCES practice_sessions(session_id) ON DELETE CASCADE,
    role TEXT NOT NULL DEFAULT 'testing'
        CHECK (role IN ('origin', 'testing', 'verification')),
    added_at TEXT NOT NULL,
    PRIMARY KEY (hypothesis_id, session_id)
);
CREATE INDEX IF NOT EXISTS idx_cohort_sessions_session
    ON hypothesis_cohort_sessions(session_id, hypothesis_id);

-- 6. Per-Cohort Individual Run Overrides (independent of global run_curations)
CREATE TABLE IF NOT EXISTS hypothesis_cohort_runs (
    hypothesis_id TEXT NOT NULL REFERENCES hypothesis_cohorts(hypothesis_id) ON DELETE CASCADE,
    run_id TEXT NOT NULL,
    state TEXT NOT NULL
        CHECK (state IN ('included', 'excluded')),
    reason TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (hypothesis_id, run_id)
);
CREATE INDEX IF NOT EXISTS idx_cohort_runs_run_id
    ON hypothesis_cohort_runs(run_id, hypothesis_id);

-- 7. Mutable Stage 1 & Cancel-Entry Checkpoints (preserves Slice 1 pending_deletes DDL untouched)
CREATE TABLE IF NOT EXISTS pending_delete_checkpoints (
    run_id TEXT PRIMARY KEY REFERENCES pending_deletes(run_id) ON DELETE CASCADE,
    tombstone_id TEXT NOT NULL REFERENCES deleted_tombstones(tombstone_id) ON DELETE RESTRICT,
    stage1_target_paths_json TEXT NOT NULL DEFAULT '[]',
    stage1_markers_json TEXT NOT NULL DEFAULT '[]',
    stage1_watcher_revision INTEGER,
    stage1_recovery_mode TEXT
        CHECK (stage1_recovery_mode IS NULL OR stage1_recovery_mode IN (
            'normal_step1b', 'post_step1b_invariant_only', 'skipped_no_targets'
        )),
    pre_cancel_stage TEXT
        CHECK (pre_cancel_stage IS NULL OR pre_cancel_stage IN (
            'recorded', 'watcher_tombstoning', 'watcher_tombstoned',
            'stage1_conflict', 'citation_conflict'
        )),
    updated_at TEXT NOT NULL
);

-- 8. Deferred Predicate Pin-Clear Outbox with Stage 0 Pin Identity & Generation Fields
CREATE TABLE IF NOT EXISTS pending_pin_clears (
    clear_id TEXT PRIMARY KEY,
    tombstone_id TEXT NOT NULL REFERENCES deleted_tombstones(tombstone_id) ON DELETE RESTRICT,
    map_uid TEXT NOT NULL,
    comparability_key TEXT NOT NULL,
    target_hypothesis_ids_json TEXT NOT NULL DEFAULT '[]',
    clear_if_empty_comp INTEGER NOT NULL DEFAULT 0 CHECK (clear_if_empty_comp IN (0, 1)),
    stage0_pin_identity_mode TEXT NOT NULL CHECK (
        stage0_pin_identity_mode IN (
            'generation_token', 'observational_timestamp_only', 'unverified'
        )
    ),
    stage0_pin_generation_id TEXT,
    stage0_pin_capture_status TEXT NOT NULL
        CHECK (stage0_pin_capture_status IN ('captured_present', 'captured_absent', 'unverified')),
    stage0_prefs_path TEXT,
    stage0_pin_comparability_key TEXT,
    stage0_pin_hypothesis_id TEXT,
    stage0_pin_updated_at TEXT,
    stage0_pin_sha256 TEXT,
    stage0_capture_detail TEXT,
    observed_pin_json TEXT,
    resolution_code TEXT,
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'applied', 'superseded', 'deferred_unverified', 'failed')),
    attempt_count INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pending_pin_clears_status
    ON pending_pin_clears(status, created_at ASC)
    WHERE status = 'pending';

-- 9. Watcher Requeue Outbox (restored tombstones with optional capture requeue)
CREATE TABLE IF NOT EXISTS pending_watcher_requeues (
    requeue_id TEXT PRIMARY KEY,
    tombstone_id TEXT NOT NULL REFERENCES deleted_tombstones(tombstone_id) ON DELETE RESTRICT,
    run_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'applied', 'source_missing', 'failed')),
    attempt_count INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pending_watcher_requeues_status
    ON pending_watcher_requeues(status, created_at ASC)
    WHERE status = 'pending';

-- 10. Durable Per-File Deletion Outcomes (obs_npz + external source captures)
CREATE TABLE IF NOT EXISTS tombstone_file_outcomes (
    tombstone_id TEXT NOT NULL REFERENCES deleted_tombstones(tombstone_id) ON DELETE RESTRICT,
    file_path TEXT NOT NULL,
    file_kind TEXT NOT NULL CHECK (file_kind IN ('obs_npz', 'source_capture')),
    status TEXT NOT NULL CHECK (status IN (
        'not_requested', 'unlinked', 'already_missing', 'rejected_unsafe', 'failed_transient'
    )),
    detail TEXT,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (tombstone_id, file_path)
);
CREATE INDEX IF NOT EXISTS idx_tombstone_file_outcomes_status
    ON tombstone_file_outcomes(status, tombstone_id);

-- 11. Durable Watcher CAS Restore & Stage 1 Drift Conflict Audit Table
CREATE TABLE IF NOT EXISTS tombstone_receipt_conflicts (
    conflict_id TEXT PRIMARY KEY,
    tombstone_id TEXT NOT NULL REFERENCES deleted_tombstones(tombstone_id) ON DELETE RESTRICT,
    run_id TEXT NOT NULL,
    source_path TEXT NOT NULL,
    conflict_phase TEXT NOT NULL
        CHECK (conflict_phase IN ('stage1_precheck', 'stage1_recovery', 'cancel_restore')),
    expected_stage1_revision INTEGER,
    actual_watcher_revision INTEGER,
    expected_stage1_updated_at TEXT,
    actual_status TEXT NOT NULL,
    actual_last_error TEXT,
    actual_updated_at TEXT NOT NULL,
    detail TEXT,
    resolution TEXT NOT NULL DEFAULT 'unresolved'
        CHECK (resolution IN ('unresolved', 'acknowledged', 'superseded_by_cancel')),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_receipt_conflicts_unresolved
    ON tombstone_receipt_conflicts(resolution, created_at ASC)
    WHERE resolution = 'unresolved';

-- 12. Durable Recovery, Anomaly & Pin-Intent Preservation Audit Events
CREATE TABLE IF NOT EXISTS tombstone_audit_events (
    event_id TEXT PRIMARY KEY,
    tombstone_id TEXT NOT NULL REFERENCES deleted_tombstones(tombstone_id) ON DELETE RESTRICT,
    run_id TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK (event_type IN (
        'stage1_invariant_recovery',
        'stage1_conflict_detected',
        'cancel_conflict_preserved',
        'anomalous_delete_flagged',
        'anomalous_delete_resolved',
        'pin_clear_superseded',
        'pin_clear_deferred_unverified'
    )),
    recovery_mode TEXT,
    detail TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tombstone_audit_events_tombstone
    ON tombstone_audit_events(tombstone_id, created_at ASC, event_id ASC);
CREATE INDEX IF NOT EXISTS idx_tombstone_audit_events_type
    ON tombstone_audit_events(event_type, created_at DESC);
"""


def create_practice_tables(conn: sqlite3.Connection) -> None:
    """Install the additive schema inside the caller's transaction."""
    statement = ""
    for line in _DDL.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            conn.execute(statement)
            statement = ""
