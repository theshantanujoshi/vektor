# Practice Lifecycle, Tombstones & Locking Primitives (M4 Slice 1)

Technical reference for **M4 Slice 1** protections merged at commit `41ec08b`.

> **Implementation Scope Notice:** Only Slice 1 lifecycle protection primitives exist on `main` today (**Implemented**, **Verified**, **Accepted**). High-level `PracticeStore` / `PracticeService` session management, multi-session cohort orchestration, and practice web/CLI endpoints remain **Planned / Unimplemented / Not authorized** (see [Slices 2–5 Roadmap](../m4/SLICES_2_TO_5_ROADMAP.md)).

---

## 1. Canonical Telemetry Fingerprinting ([`src/vektor/practice/fingerprint.py`](../../src/vektor/practice/fingerprint.py))

- **`compute_canonical_telemetry_sha256(run: CanonicalRun) -> str`:**
  - Serializes `{"v": 1, "game": run.context.game.strip().lower(), "observations": [...]}` as normalized 9-tuples `[seq, t_ms, pos, vel, speed_ms, heading, up, inputs, extras]`.
  - `_normalize_value()` checks `bool` strictly before `int`/`float`, enforces `math.isfinite`, rounds floats to 6 decimal places (collapsing `-0.0` to `0.0`), and sorts dictionary keys cleanly (`allow_nan=False`).
  - Intentionally ignores `run_id`, `player_id`, `is_reference`, `map_or_seed`, `ruleset`, `patch`, `created_at`, provenance, events, decisions, and outcomes so re-ingesting identical driving telemetry across Openplanet JSONL, TMDojo CSV/JSON, `--ref`, or renamed `--run-id` resolves to the exact same digest.
- **`compute_file_raw_sha256(path: Path) -> str`:** Raw byte SHA-256 (`hashlib.file_digest`), used only during lazy legacy tombstone fallback.
- **`DeletedRunTombstoneError(RuntimeError)`:** Carries `tombstone_id`, `run_id`, `comparability_key`, `matched_by`, and `reason`.

---

## 2. Fail-Closed Tombstone & Guard Readers ([`src/vektor/practice/tombstones.py`](../../src/vektor/practice/tombstones.py))

Schema helpers initialized inside `practice.db`:
- `ensure_tombstones_schema(conn)` creates `deleted_tombstones` and partial `WHERE status = 'active'` indexes (`idx_tombstones_run_id`, `idx_tombstones_comp_sha`, `idx_tombstones_comp_raw_sha`).
- `ensure_lifecycle_guard_schema(conn)` creates `run_curations` (`curation_status`, indexed via `idx_run_curations_status`) and `pending_deletes` (`stage`, indexed via `idx_pending_deletes_stage`).

### Fast Absent Path vs. Fail-Closed Initialization Safety
- `list_pending_delete_run_ids()`, `list_excluded_run_ids()`, `is_run_pending_delete_outbox()`, `assert_runs_not_deleting()`, and `check_ingestion_tombstone()` (returning `TombstoneMatch | None`) return fast no-op results **only when `practice.db` does not exist on disk**.
- Whenever `practice.db` exists on disk, queries open a read-only WAL connection (`?mode=ro`, `timeout=15.0`, `PRAGMA busy_timeout=15000`) with up to `5` exponential backoff retries (`0.02s` base) on transient `"locked"`, `"busy"`, or `"no such table"` errors—**failing closed with `TombstoneReadinessError`** if required guard tables remain missing rather than bypassing protection.

### Two-Phase Lazy `check_ingestion_tombstone()` Lookup
1. **Phase 1 (always runs when `practice.db` exists):** Matches `status = 'active'` rows by global `run_id` OR `(telemetry_sha256 IS NOT NULL AND comparability_key = ? AND telemetry_sha256 = ?)` (`run_id` ordered ahead of `telemetry_sha256`, tie-broken deterministically by `created_at ASC, tombstone_id ASC`). Legacy `(NULL, NULL)` rows match strictly by global `run_id` only.
2. **Phase 2 (lazy raw-file hash trigger):** Runs **only** if Phase 1 missed, `source_path` exists on disk, and an indexed query confirms an active legacy row (`telemetry_sha256 IS NULL AND raw_file_sha256 IS NOT NULL`) exists for that `comparability_key`. Only then does it call `compute_file_raw_sha256(source_path)` to avoid unnecessary disk hashing during normal ingestion.
3. **Eligibility & Deletion Guard Errors (`tombstones.py`):**
   - `RunPendingDeletionError`: standalone exception carrying `run_ids` when an operation targets or cites an actively deleting run.
   - `RunLifecycleEligibilityError`: standalone exception carrying `(code, run_ids, detail)` when run/reference/baseline/candidate/hypothesis eligibility changes mid-flight before pre-commit lock validation.
   - `TombstoneMatch`: frozen result `(tombstone_id, run_id, comparability_key, matched_by, reason)` returned when `check_ingestion_tombstone()` blocks an incoming capture.

---

## 3. Cross-Thread & Cross-Process Lifecycle Locks

`tombstones.py` exposes two reentrant OS-backed lock context managers (default `timeout_s = 15.0`, never unlinking lockfiles on exit to avoid inode races):

- **`lifecycle_operation_lock(base_dir)`** -> `<base_dir>/.practice_lifecycle.lock`
- **`delete_execution_lock(base_dir)`** -> `<base_dir>/.practice_delete_exec.lock`

**Exact implementation properties:**
- Thread registry (`_LOCK_ENTRIES`) guarded by `_REGISTRY_GUARD = threading.Lock()`, keyed by `(kind, resolved_lock_path_lower)` so concurrent first-time callers share one `threading.RLock`.
- Single absolute monotonic deadline governs both `entry.rlock.acquire()` and non-blocking OS byte-0 lock polling (`msvcrt.locking(..., msvcrt.LK_NBLCK, 1)` on Windows; `fcntl.flock(..., LOCK_EX | LOCK_NB)` on POSIX).
- Thread-local stack enforces strict DAG lock ordering:
  ```text
  delete_execution_lock  ->  lifecycle_operation_lock  ->  SQLite BEGIN IMMEDIATE
  ```
  Attempting to acquire `delete_execution_lock` while the current thread already holds `lifecycle_operation_lock` raises `RuntimeError("Lock ordering violation...")`.
- Helpers `is_lifecycle_operation_lock_held(base_dir)` and `is_delete_execution_lock_held(base_dir)` allow inner methods (`LocalRunStore._delete_run_staged_recovery`) to verify caller lock ownership on the current thread.

---

## 4. Protected Storage & Watcher Rules

### Store Deletion Cascades & Snapshot Ownership (`LocalRunStore._execute_delete_run_tx`)
All mutations execute atomically inside `_write_tx()` (`isolation_level=None`, `PRAGMA busy_timeout = 15000`, explicit `BEGIN IMMEDIATE` / `COMMIT` / `ROLLBACK`):
- **Reference Guard (`force=False`):** Inspects surviving attributions (`target_run_id != run_id`) and `track_snapshots` rows containing `run_id`. Any citation in attributions, or in snapshots with `"other"`/`"unknown"` ownership or cited by an external surviving hypothesis, raises `ReferenceCitationError` cleanly before any writes.
- **Attribution Pruning & Cascade:** Surviving attributions with `remaining_refs >= 1` drop `run_id` and record `reference_pruned:<run_id>` in `provenance.note`; attributions left with `0` references are cascade-deleted (preserving schema `min_length=1`).
- **Three-State Track Snapshot Ownership (`_classify_snapshot_ownership`):**
  - `"owned"`: `payload["owner_run_id"] == run_id` (or legacy fallback `snapshot_id == f"snap_{run_id}_{comp_key}"` when `"owner_run_id"` key is absent). Deleted if empty after pruning or orphaned with no surviving citing hypothesis.
  - `"unknown"`: `"owner_run_id"` explicitly present as `None`. **Never** authorizes orphan cleanup on unrelated snapshots (including already-empty snapshots); fails closed if `force=False` when deletion would affect a citation; removes a snapshot only if `force=True` and this deletion actually removed `run_id` leaving `0` refs/lines (`became_empty`).
  - `"other"`: owned by a different run; deleted only if this deletion removes `run_id`, leaves it empty, and `force=True`.
- **Hypothesis Cascade & Terminal Verdict Invalidation:** Hypotheses whose `attribution_id` was deleted or whose `baseline_run_ids` shrinks to empty are cascade-deleted. Surviving hypotheses whose `followup_run_ids`, `baseline_run_ids`, `evidence_refs`, backing attribution, or snapshot was affected have evidence pruned (`pruned_evidence_refs:...`) and—if previously in a terminal status (`SUPPORTED`, `REFUTED`, `INCONCLUSIVE`, `NOT_EXECUTED`)—are reset to `PROPOSED` with cleared `followup_run_ids=[]`, `evaluation_summary={}`, `verdict_invalidated:<status>:deleted_run:<run_id>`, and IDs listed in `DeleteRunReport.invalidated_hypothesis_ids`.

### Staged Recovery Path (`LocalRunStore._delete_run_staged_recovery`)
Private Stage 2 entry point enforcing three nested fences: current thread holds `delete_execution_lock` -> pre-check `pending_deletes` outbox -> acquire `lifecycle_operation_lock` -> second outbox check (`is_run_pending_delete_outbox`) to close stale-precondition races -> `_write_tx()`.

### Direct Mutators & Terminal Verdict Grant
- `save_run`, `save_attributions`, `save_track_snapshot`, `set_run_reference`, and `transition_hypothesis_status` all acquire `lifecycle_operation_lock` and call `assert_runs_not_deleting()` before writing. `save_run` checks pending deletion *before* writing `.npz` frames to disk.
- Terminal `save_hypothesis()` requires an active one-shot `_VerifiedVerdictGrant` claimed exclusively inside `verify_hypothesis_on_runs()` via `_claim_verified_verdict_issuer()` (verified by `db_path`, object identity `hypothesis is grant.hypothesis`, `hypothesis_id`, `status`, and `_has_valid_evaluation_summary()`).

### Pipeline & Watcher Exclusion Guarantees
- **`RunExcludedError`** (`pipeline.py`): Raised directly when explicit target/reference/follow-up runs are soft-excluded in `practice.db` (distinct from generic `ValueError` and `RunPendingDeletionError`).
- **`WatcherStore.reset_receipts_for_retry(source_paths=...)` (`watcher/db.py`):** Passing `source_paths=[]` returns `[]` without falling through to bulk reset; explicit and bulk paths both exclude `status = 'ignored' AND COALESCE(last_error, '') = 'deleted_by_operator'`. Restoring deleted receipts requires explicit `restore_deleted_receipts_by_run_id()` or `reset_deleted_receipts_by_run_ids()`.
- **`TelemetryWatcherService` (`watcher/service.py`):** Records `DeletedRunTombstoneError` catches cleanly as `status='ignored'`, `last_error='deleted_by_operator'`, and skips `list_pending_delete_run_ids()` when auto-analyzing new runs.
