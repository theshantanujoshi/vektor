# Data Deletion, Backups & Recovery Runbook

Operational safeguards, pre-change backups, and Slice 1 (`41ec08b`) storage/fencing boundaries for run deletion and `practice.db` tombstones.

---

## 1. Critical Irreversibility Warning

> **Slice 1 Implementation Boundary (No End-to-End Deletion Workflow on `main`):** Merged M4 Slice 1 (`41ec08b`) provides **low-level storage, lock, and tombstone primitives only** (`LocalRunStore.delete_run()` for `vektor.db`, `practice.db` tombstone/outbox schema and fail-closed ingestion checks, and watcher receipt-ignore preservation). The high-level deletion orchestrator, automated multi-stage crash recovery / reconciliation, CLI commands, API routes, and UI controls belong to planned Slices 2–4 and are **Unimplemented** on `main` (exact orchestration interfaces remain `TBD`).
>
> **Operator Warning:** Do **not** manually assemble ad-hoc deletions by combining `LocalRunStore.delete_run()`, shell deletions of `.npz`/`.jsonl` files, watcher database edits, or direct `practice.db` writes on real user data (`~/.vektor`). Leave production run deletion until coordinated Slice 2+ orchestration is implemented and accepted; test low-level primitives only against backed-up scratch directories.

Whether invoked via low-level primitives in testing or via planned Slices 2–4 orchestration later, run deletion and source-file removal are **destructive and irreversible once executed**:

- **Scope of `LocalRunStore.delete_run()` alone:** Calling `LocalRunStore.delete_run()` modifies `vektor.db` (removing the run's `runs` row, its `target_run_id` `attributions`, cascaded `CoachingHypothesis` rows, and pruned/deleted owned `track_snapshots`) and returns `obs_npz_path`; it does **not** itself unlink `.npz`/`.jsonl` source files, create tombstones in `practice.db`, or coordinate updates across `practice.db` and `watcher.db`.
- Removing `practice.db` **never restores** deleted SQLite rows, deleted `.npz` files, or unlinked `.jsonl` captures.
- Deleting `practice.db` while runs/captures remain intact drops tombstone/curation state; re-creating `practice.db` cleanly requires proper schema initialization (`ensure_tombstones_schema` + `ensure_lifecycle_guard_schema`) because a half-initialized `practice.db` fails ingestion closed (`TombstoneReadinessError`).

---

## 2. Pre-Deletion / Pre-Upgrade Backup Procedure

Before running destructive maintenance or testing M4 operations on non-scratch data, stop `vektor ui` / `vektor watch` and back up your entire data directory plus any Openplanet captures:

```powershell
$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$srcHome = if ($env:VEKTOR_HOME) { $env:VEKTOR_HOME } else { Join-Path $env:USERPROFILE ".vektor" }
$backupDir = "<backup-root>\vektor_backup_$stamp"

Copy-Item -Recurse -Force -LiteralPath $srcHome -Destination (Join-Path $backupDir "vektor_home")
# Optional: also back up Openplanet capture JSONL archive
Copy-Item -Recurse -Force -LiteralPath (Join-Path $env:USERPROFILE "OpenplanetNext\PluginStorage\vektor\runs") -Destination (Join-Path $backupDir "openplanet_runs")
```

Verify SQLite files copied consistently after all locks (`watcher.lock`, `narrator.lock`, `.practice_*.lock`) are quiescent (processes exited cleanly).

---

## 3. How Slice 1 Protects Against Partial Deletion & Corruption

1. **Reference Citation Protection (`force=False` default):** `LocalRunStore.delete_run(run_id, force=False)` refuses with `ReferenceCitationError` (and zero DB changes) if `run_id` is cited by another target run's `attributions`, by any `"other"`/`"unknown"`-ownership `track_snapshots` row, or by external surviving hypotheses.
2. **Explicit Cascade Rules (`force=True`):**
   - Multi-reference surviving attributions prune `run_id` and record `reference_pruned:<run_id>` in provenance; single-reference attributions with 0 remaining refs are deleted alongside hypotheses pointing to them.
   - Surviving hypotheses in a terminal status (`SUPPORTED`, `REFUTED`, `INCONCLUSIVE`, `NOT_EXECUTED`) whose baselines, follow-ups, `evidence_refs`, backing attribution, or snapshot were pruned/deleted are automatically reset to `PROPOSED` (`followup_run_ids=[]`, `evaluation_summary={}`, `verdict_invalidated:...` note, returned in `DeleteRunReport.invalidated_hypothesis_ids`).
3. **Atomic Transaction Rollback:** `_execute_delete_run_tx()` runs inside explicit `BEGIN IMMEDIATE ... COMMIT/ROLLBACK`; any corrupt row mid-deletion rolls back all writes across `runs`, `attributions`, `track_snapshots`, and `hypotheses`.
4. **Watcher Re-Ingestion Block:** Marking watcher receipts as `status='ignored'`, `last_error='deleted_by_operator'` prevents explicit and bulk `WatcherStore.reset_receipts_for_retry()` calls from resurrecting deleted captures, while `check_ingestion_tombstone()` blocks duplicate `run_id` or canonical telemetry / legacy raw SHA-256 re-uploads across all ingest paths.
5. **Internal Lock & Outbox Precondition Fence:** `_delete_run_staged_recovery()` acquires both `delete_execution_lock` and `lifecycle_operation_lock` and performs two `pending_deletes` outbox checks before executing `_execute_delete_run_tx()`. It acts strictly as an internal precondition and lock fence around single-run SQLite deletion; it is **not** a complete crash-recovery mechanism, startup reconciler, or multi-stage outbox workflow (those remain **Unimplemented** on `main` until Slices 2+).
6. **Immutable `narrator.db` Audit Rows:** Past rows in `narrator.db` remain intact as historical records; they are neither deleted during `delete_run()` nor permitted to bypass `store.load_run()` / `store.load_hypothesis()` checks on new requests.

> **Planned Orchestration & Recovery Surfaces Note:** End-to-end deletion orchestration, automated crash recovery / reconciliation over `pending_deletes`, external `.npz`/`.jsonl` unlinking, and high-level operator recovery surfaces (`cancel_pending_delete`, `restore_tombstone`, UI tombstone drawer, CLI `vektor run` commands) belong to planned Slices 2–4 (exact interfaces remain `TBD`) and are **Unimplemented** on `main`. See [Slices 2–5 Roadmap](../m4/SLICES_2_TO_5_ROADMAP.md).
