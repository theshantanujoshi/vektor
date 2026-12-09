# Storage, SQLite/NPZ Responsibilities & Consistency Boundaries

This page documents the primary persisted artifacts under `~/.vektor` or `VEKTOR_HOME`.

---

## 1. Complete Local Storage Inventory

| File / Path | Owner Module(s) | Format / Mode | Responsibility |
| :--- | :--- | :--- | :--- |
| `vektor.db` | `LocalRunStore` ([`store.py`](../../src/vektor/storage/store.py)) | SQLite WAL | Metadata for `runs`, `attributions`, `hypotheses`, `track_snapshots`, `public_sources` |
| `observations/<sanitized_run_id>.npz` | `LocalRunStore` ([`store.py`](../../src/vektor/storage/store.py)) | Compressed NumPy archive | Vectorized per-frame arrays (`pos`, `vel`, `speed_ms`, `heading`, `up`, inputs/extras, provenance) |
| `watcher.db` | `WatcherStore` ([`watcher/db.py`](../../src/vektor/watcher/db.py)) | SQLite WAL | `watch_sources`, `ingest_receipts`, `watcher_meta` monotonic UI revision tracking |
| `narrator.db` | `NarratorStore` ([`narrator/db.py`](../../src/vektor/narrator/db.py)) | SQLite WAL | Immutable historical queue/results table `narrations` |
| `practice.db` | [`PracticeStore`](../../src/vektor/practice/db.py) and [Slice 1 guards](../../src/vektor/practice/tombstones.py) | SQLite WAL | Versioned sessions, cohorts, curations, tombstones, deletion checkpoints, and outboxes |
| `pin_generations.db` | [`DurablePinGenerationStore`](../../src/vektor/practice/generations.py) | SQLite | Pin generations and in-flight intent records bound to the overlay preferences file |
| `overlay_prefs.json` | `OverlayPrefsStore` ([`overlay/prefs.py`](../../src/vektor/overlay/prefs.py)) | Atomic temp-replace JSON | HUD lookahead/flash/respawn prefs + `pinned_by_map` focus pins |
| `narrator_prefs.json` | `NarratorPrefsStore` ([`narrator/config.py`](../../src/vektor/narrator/config.py)) | Atomic temp-replace JSON | Persisted local LLM endpoint, model, token, temperature, `allow_remote` prefs |
| `watcher.lock` | `WatcherLock` ([`watcher/locking.py`](../../src/vektor/watcher/locking.py)) | OS-backed PID/owner lock | Enforces single active `TelemetryWatcherService` (`standalone` vs `embedded`) |
| `narrator.lock` | `NarratorLock` ([`narrator/locking.py`](../../src/vektor/narrator/locking.py)) | OS-backed PID/owner lock | Enforces single active `NarratorWorkerService` (`ui` vs temporary `cli`) |
| `.practice_lifecycle.lock` | `lifecycle_operation_lock` ([`tombstones.py`](../../src/vektor/practice/tombstones.py)) | OS byte-0 lock | Cross-thread + cross-process serialization of run/hypothesis mutations |
| `.practice_delete_exec.lock` | `delete_execution_lock` ([`tombstones.py`](../../src/vektor/practice/tombstones.py)) | OS byte-0 lock | Outer lock serializing staged deletion recovery |

---

## 2. SQLite vs. NPZ Split (`LocalRunStore`)

- **Metadata & JSON payloads stay in SQLite (`vektor.db`):** Fast filtering by `(comparability_key, is_reference)`, `target_run_id`, and `hypothesis_id` happens via B-tree indexes (`idx_runs_comp`, `idx_attr_run`, `idx_hyp_comp`, `idx_snap_comp`).
- **Heavy 60 Hz sample vectors stay in compressed `.npz` (`observations/`):** Filenames are sanitized via `_safe_npz_stem(run_id)`. Deleting a run via `LocalRunStore.delete_run()` removes the SQLite row and returns `obs_npz_path` in `DeleteRunReport` (actual `.npz` file unlink is orchestrated outside the SQLite transaction).
- **Zero M4 `vektor.db` DDL Changes:** Slice 1 intentionally keeps the 5-table M1 schema of `vektor.db` unchanged (`runs`, `attributions`, `hypotheses`, `track_snapshots`, `public_sources`).

---

## 3. Transactional & Cross-Store Consistency Rules

1. **Explicit Write Transactions (`_write_tx()`):** `LocalRunStore` opens connections with `isolation_level=None`, `PRAGMA busy_timeout = 15000`, and explicit `BEGIN IMMEDIATE` / `COMMIT` / `ROLLBACK` so any mid-transaction deserialization/constraint failure rolls back every `runs`, `attributions`, `track_snapshots`, and `hypotheses` write atomically.
2. **Read-Only UI Change Detection (`ProjectionService`):** Tracks `PRAGMA data_version` to avoid stale cached alignments without holding write locks across `vektor.db`.
3. **Fail-Closed Cross-DB `practice.db` Reads:** Whenever `practice.db` is present on disk, `tombstones.py` verifies `deleted_tombstones`, `pending_deletes`, and `run_curations` under read-only WAL retries and raises `TombstoneReadinessError` rather than falling through if tables are missing.

---

## 4. Cross-store recovery

- **Immutable Historical Audit Snapshot Exception (`narrator.db`):** Because [`src/vektor/narrator/`](../../src/vektor/narrator) is frozen at `0` diff against `m3-complete`, `narrator.db` `narrations` rows retain their recorded `target_id` and JSON payloads even if a run, attribution, or hypothesis is later deleted from `vektor.db`. Live API and CLI narrator endpoints gate on live `store.load_run()` / `store.load_hypothesis()` state so deleted entities cannot be newly debriefed.
- The practice service commits each deletion stage separately and reconciles from durable checkpoints. Watcher receipt restoration uses a batch comparison and swap with a persisted revision from the marking phase. Pin writes reserve a new generation before replacing the preferences file. Recovery retires identity when a write was interrupted, even if the preferences file has the same bytes. [Deletion and recovery](../operations/deletion-backup-and-recovery.md)
