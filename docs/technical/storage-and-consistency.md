# Local storage and consistency

This page documents the primary persisted artifacts under `~/.vektor` or `VEKTOR_HOME`.

---

## 1. Complete Local Storage Inventory

| File / Path | Owner Module(s) | Format / Mode | Responsibility |
| :--- | :--- | :--- | :--- |
| `vektor.db` | `LocalRunStore` ([`store.py`](../../src/vektor/storage/store.py)) | SQLite (WAL in server mode) | Metadata for `runs`, `attributions`, `hypotheses`, `track_snapshots`, `public_sources` |
| `observations/<sanitized_run_id>--<version>.npz` | `LocalRunStore` ([`store.py`](../../src/vektor/storage/store.py)) | Compressed NumPy archive | Vectorized per-frame arrays (`pos`, `vel`, `speed_ms`, `heading`, `up`, inputs/extras, provenance) |
| `watcher.db` | `WatcherStore` ([`watcher/db.py`](../../src/vektor/watcher/db.py)) | SQLite WAL | `watch_sources`, `ingest_receipts`, `watcher_meta` monotonic UI revision tracking |
| `narrator.db` | `NarratorStore` ([`narrator/db.py`](../../src/vektor/narrator/db.py)) | SQLite WAL | Queue and historical results in `narrations` |
| `practice.db` | [`PracticeStore`](../../src/vektor/practice/db.py) and [lifecycle guards](../../src/vektor/practice/tombstones.py) | SQLite WAL | Versioned sessions, cohorts, curations, tombstones, deletion checkpoints, and outboxes |
| `pin_generations.db` | [`DurablePinGenerationStore`](../../src/vektor/practice/generations.py) | SQLite | Pin generations and in-flight intent records bound to the overlay preferences file |
| `overlay_prefs.json` | `OverlayPrefsStore` ([`overlay/prefs.py`](../../src/vektor/overlay/prefs.py)) | Atomic temp-replace JSON | HUD lookahead/flash/respawn prefs + `pinned_by_map` focus pins |
| `narrator_prefs.json` | `NarratorPrefsStore` ([`narrator/config.py`](../../src/vektor/narrator/config.py)) | Atomic temp-replace JSON | Persisted narrator endpoint, model, generation settings and remote opt-in |
| `watcher.lock` | `WatcherLock` ([`watcher/locking.py`](../../src/vektor/watcher/locking.py)) | OS-backed PID/owner lock | Enforces single active `TelemetryWatcherService` (`standalone` vs `embedded`) |
| `narrator.lock` | `NarratorLock` ([`narrator/locking.py`](../../src/vektor/narrator/locking.py)) | OS-backed PID/owner lock | Enforces single active `NarratorWorkerService` (`ui` or temporary `cli`) |
| `.practice_lifecycle.lock` | `lifecycle_operation_lock` ([`tombstones.py`](../../src/vektor/practice/tombstones.py)) | OS byte-0 lock | Cross-thread + cross-process serialization of run/hypothesis mutations |
| `.practice_delete_exec.lock` | `delete_execution_lock` ([`tombstones.py`](../../src/vektor/practice/tombstones.py)) | OS byte-0 lock | Outer lock serializing staged deletion recovery |

---

## 2. SQLite vs. NPZ Split (`LocalRunStore`)

- **Metadata & JSON payloads stay in SQLite (`vektor.db`):** Fast filtering by `(comparability_key, is_reference)`, `target_run_id`, and `hypothesis_id` happens via B-tree indexes (`idx_runs_comp`, `idx_attr_run`, `idx_hyp_comp`, `idx_snap_comp`).
- **Observation samples live in compressed `.npz` files.** Filenames include a sanitized `_safe_npz_stem(run_id)` and a unique version. An archive is flushed and renamed before its SQLite path is committed; a failed metadata transaction removes only the new archive. Existing archives are never overwritten. Legacy deterministic filenames remain readable and deletable through the same ownership guards. Deleting a run via `LocalRunStore.delete_run()` removes the SQLite row and returns `obs_npz_path` in `DeleteRunReport` (actual `.npz` file unlink is orchestrated outside the SQLite transaction).
- **Canonical and version metadata:** `vektor.db` retains its five domain tables (`runs`, `attributions`, `hypotheses`, `track_snapshots`, `public_sources`) and adds `storage_meta` for the comparability version. Practice sessions, curations, deletion fences, cohorts, and tombstones live in dedicated SQLite stores.

---

## 3. Transactional & Cross-Store Consistency Rules

1. **Explicit Write Transactions (`_write_tx()`):** `LocalRunStore` opens connections with `isolation_level=None`, `PRAGMA busy_timeout = 15000`, and explicit `BEGIN IMMEDIATE` / `COMMIT` / `ROLLBACK` so any mid-transaction deserialization/constraint failure rolls back every `runs`, `attributions`, `track_snapshots`, and `hypotheses` write atomically.
2. **Read-Only UI Change Detection (`ProjectionService`):** Tracks `PRAGMA data_version` to avoid stale cached alignments without holding write locks across `vektor.db`.
3. **Fail-Closed Cross-DB `practice.db` Reads:** Whenever `practice.db` is present on disk, `tombstones.py` verifies `deleted_tombstones`, `pending_deletes`, and `run_curations` under read-only WAL retries and raises `TombstoneReadinessError` rather than falling through if tables are missing.

---

## Run identity and eligibility

A run ID identifies immutable telemetry, context, and outcome inputs. Identical
reimports preserve the original import timestamp and existing analysis. Different
inputs under the same ID raise `RunIdentityConflictError` (HTTP 409 on upload).
The watcher assigns changed capture bytes a new collision-safe ID. The analysis
pipeline explicitly passes `analysis_update=True` to update decisions and segment
outcomes while checking that source inputs are unchanged.

Overlay and projection reads hold the lifecycle fence while checking exclusions,
pending deletions, and every cached geometry reference. A cached snapshot citing an
ineligible reference is rebuilt from the remaining eligible references.

## 4. Cross-store recovery

- Narrator jobs keep their recorded target IDs and payloads after canonical deletion. New narration requests check the current run or hypothesis and its evidence for eligibility. [Narration eligibility](../../src/vektor/practice/narration.py)
- The practice service commits each deletion stage separately and reconciles from durable checkpoints. Watcher receipt restoration uses a batch comparison and swap with a persisted revision from the marking phase. Pin writes reserve a new generation before replacing the preferences file. Recovery retires identity when a write was interrupted, even if the preferences file has the same bytes. [Deletion and recovery](../operations/deletion-backup-and-recovery.md)

Case-sensitive map keys and legacy recovery are documented in [Comparability key migration](../operations/comparability-migration.md).
