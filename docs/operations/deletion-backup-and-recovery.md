# Data Deletion, Backups & Recovery Runbook

Operating and recovery procedures for staged run deletion and `practice.db` tombstones.

---

## 1. Critical Irreversibility Warning

Use **Practice → Run management → Delete run** or `vektor run delete <run_id> --yes` so the deletion and its recovery checkpoints are recorded together. The CLI and UI let you request cleanup of registered source captures. [CLI reference](cli-reference.md)

Run deletion and source-file removal are irreversible once the core deletion commits.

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
5. **Internal Lock and Outbox Fence.** The staged service holds the deletion execution lock. `_delete_run_staged_recovery()` verifies that lock and the pending deletion entry, then runs the canonical SQLite deletion under the lifecycle lock.
6. **Immutable `narrator.db` Audit Rows:** Past rows in `narrator.db` remain intact as historical records; they are neither deleted during `delete_run()` nor permitted to bypass `store.load_run()` / `store.load_hypothesis()` checks on new requests.

## 4. Recover an interrupted operation

- The workstation reconciles pending deletions on startup. Review the operation report and any file cleanup or watcher conflicts in the deletion history.
- Use **Cancel deletion** or `vektor run cancel-delete <run_id>` while the canonical run exists. A cancellation can preserve watcher receipt changes when rollback cannot be verified.
- A missing canonical run without a durable deletion checkpoint requires an explicit resolution. The API exposes `POST /api/runs/{run_id}/resolve-delete` with an action and reason.
- Use **Allow reimport** or `vektor tombstone restore <tombstone_id> --reason "<reason>"` to remove the ingestion block. Use the original capture or a backup to recover the run data.
