# M4 Slice 1 acceptance record

This is the historical Slice 1 checkpoint. For the subsequent implementation and verification, see [M4 runtime acceptance](../M4_RUNTIME_ACCEPTANCE.md).

Baseline commit: `41ec08b40c12c8125f9999d8844d6cbb9a1a4aa6` (`main`, PR [#1](https://github.com/theshantanujoshi/vektor/pull/1))  
M1–M3 Frozen Baseline: `m3-complete` (`422ac74a` / `2bd5263`)  
Pre-M4 Overlay Baseline: `0ada3b7`

> **Historical program status at 41ec08b**
> - **M4 Slice 1:** **Implemented**, **Verified**, **Accepted** (merged into `main` at `41ec08b`).
> - **M4 Overall:** **Not accepted** (pending Slices 2–5).
> - **M4 Slices 2–5:** **Planned**, **Unimplemented**, **Not authorized**.

---

## 1. M4 Program Objectives & Non-Goals

### Objectives
- Preserve deterministic analytical truth (`m3-complete` core/alignment/attribution/hypothesis/narrator frozen at `0` diff) and pre-M4 `overlay/` behavior (`0` diff vs `0ada3b7`).
- Add durable, comparability-scoped deletion tombstones and crash-safe cross-process/cross-thread lifecycle locking (`Slice 1` — **Implemented**).
- Build hybrid practice sessions, soft vs hard run curation, multi-session `TESTING` hypothesis cohorts with crash-atomic verification, cross-session progression analytics, API/CLI endpoints, Workstation UI panels, and isolated live Trackmania acceptance (`Slices 2–5` — **Planned**, **Unimplemented**, **Not authorized**).

### Non-Goals
- No schema DDL changes to `vektor.db`, `watcher.db`, or `narrator.db` (state additions isolate inside `practice.db`).
- No relaxation of deterministic verification: terminal verdicts (`SUPPORTED`, `REFUTED`, `INCONCLUSIVE`, `NOT_EXECUTED`) can originate only from `verify_hypothesis_on_runs()` -> `evaluate_hypothesis()`.
- No modifications to frozen M1–M3 engines, M2-C overlay state machine, or real `~/.vektor` user data during development/acceptance tests.

---

## 2. Explicit Status Breakdown (`main` @ `41ec08b`)

| Scope Item | Implementation | Verification | Authorization / Acceptance |
| :--- | :--- | :--- | :--- |
| **M1–M3 Engine, Adapters, UI, Overlay, Narrator** | **Implemented** | **Verified** | **Accepted** (`m3-complete` & `0ada3b7`) |
| **M4 Slice 1 (`vektor.practice` + Store/Pipeline/Watcher guards)** | **Implemented** (`41ec08b`) | **Verified** (`102/102` post-merge) | **Accepted** |
| **M4 Slice 2 (`PracticeStore`, `PracticeService`, sessions/cohorts/reconcile)** | **Unimplemented** | — | **Planned** · **Not authorized** |
| **M4 Slice 3 (Practice FastAPI routes & CLI commands)** | **Unimplemented** | — | **Planned** · **Not authorized** |
| **M4 Slice 4 (Workstation React session & progression UI)** | **Unimplemented** | — | **Planned** · **Not authorized** |
| **M4 Slice 5 (Full E2E, isolated live Trackmania gate, `M4_RUNTIME_ACCEPTANCE.md`)** | **Unimplemented** | — | **Planned** · **Not authorized** |
| **M4 Program Release** | Partial (Slice 1 only) | Partial (Slice 1 only) | **Not accepted** |

---

## 3. Slice 1 Implementation Inventory (`41ec08b`, 9 Files, `+4393/-147`)

See [Practice Lifecycle Technical Reference](../technical/practice-lifecycle.md) for detailed API/lock/cascade behavior.

- **New package [`src/vektor/practice/`](../../src/vektor/practice):**
  - [`__init__.py`](../../src/vektor/practice/__init__.py) — exports lifecycle errors, hashing functions, lock context managers, and tombstone/guard query helpers.
  - [`fingerprint.py`](../../src/vektor/practice/fingerprint.py) — `compute_canonical_telemetry_sha256()`, `compute_file_raw_sha256()`, `DeletedRunTombstoneError`.
  - [`tombstones.py`](../../src/vektor/practice/tombstones.py) — `ensure_tombstones_schema()`, `ensure_lifecycle_guard_schema()`, `lifecycle_operation_lock()`, `delete_execution_lock()`, fail-closed read-only `practice.db` query helpers, `TombstoneReadinessError`, `RunPendingDeletionError`, `RunLifecycleEligibilityError`.
- **Protected Store / Pipeline / Watcher extensions:**
  - [`src/vektor/storage/store.py`](../../src/vektor/storage/store.py) — `_write_tx()`, `DeleteRunReport`, `ReferenceCitationError`, `HypothesisTransitionConflictError`, `_VerifiedVerdictGrant` / `_claim_verified_verdict_issuer()`, `_classify_snapshot_ownership()` (`owned` / `other` / `unknown`), `_delete_run_staged_recovery()`, terminal verdict invalidation on evidence loss.
  - [`src/vektor/pipeline.py`](../../src/vektor/pipeline.py) — `RunExcludedError`, bounded two-phase lazy tombstone + pending-delete check in `ingest_run()`, pre-commit run/reference/hypothesis basis revalidation under `lifecycle_operation_lock`, closure-scoped grant issuance in `verify_hypothesis_on_runs()`.
  - [`src/vektor/watcher/db.py`](../../src/vektor/watcher/db.py) & [`src/vektor/watcher/service.py`](../../src/vektor/watcher/service.py) — `mark_receipt_ignored_by_run_id()`, `restore_deleted_receipts_by_run_id()`, `reset_deleted_receipts_by_run_ids()`, `deleted_by_operator` exclusion in `reset_receipts_for_retry()`, `DeletedRunTombstoneError` catch & pending-delete ref filtering during auto-analyze.
- **New unit & concurrency tests:**
  - [`tests/unit/test_practice_fingerprint_and_tombstone.py`](../../tests/unit/test_practice_fingerprint_and_tombstone.py) (`12` tests)
  - [`tests/unit/test_storage_protected_extensions.py`](../../tests/unit/test_storage_protected_extensions.py) (`10` tests)

---

## 4. Acceptance & Verification Evidence on Merged `main` (`41ec08b`)

### Post-Merge Verification Results (`task-1766`, Isolated on `D:`)
- **Preconditions:** Fresh empty `VEKTOR_HOME` and `--basetemp` outside the repository on drive `D:` (~`176.08 GiB` free); real user `~/.vektor` directory untouched.
- **Full Pytest Suite (`.venv\Scripts\python.exe -m pytest tests -v --basetemp ...`):**
  - **Exit code:** `0`
  - **Result:** **`102 passed, 0 failed, 0 errors, 0 skipped`** (`26` Python test files)
  - **Warnings:** `1` (`StarletteDeprecationWarning` from `fastapi/testclient.py:1`)
  - **Duration:** `336.74s` (`0:05:36`)
- **Ruff (`ruff check src tests`):** Exit `0` (`All checks passed!`)
- **M1–M3 Frozen-Path Diff Gate (`m3-complete`):** Exit `0` (`0` diff lines across `core/`, `alignment/`, `attribution/`, `hypothesis/`, `coaching/`, `adapters/`, `narrator/`, `plugins/openplanet_vektor/`, `watcher/locking.py`, `watcher/readiness.py`, `pyproject.toml`, `uv.lock`)
- **Overlay Preservation Diff Gate (`0ada3b7`):** Exit `0` (`0` diff lines across `src/vektor/overlay/`)

*(Note: An earlier pre-commit test run on `C:` scratch paths failed 3 late tests due to `C:` hitting `0` free bytes; routing isolated storage to `D:` passed `102/102` both pre-commit [`276.66s`] and post-merge on `main` [`336.74s`].)*

---

## 5. Timestamp Provenance Record (PR #1 / `0ada3b7..41ec08b`)

For strict historical audit clarity, commit metadata and GitHub event timestamps in Slice 1 PR [#1](https://github.com/theshantanujoshi/vektor/pull/1) carry distinct origins:

| Commit / Event | Recorded Timestamp (`+05:30` / `UTC`) | Provenance Classification |
| :--- | :--- | :--- |
| `daece11` — `feat(practice): ...` | Author & Commit: `2026-12-04T19:15:00+05:30` (`13:45:00Z`) | Deliberately backdated local administrative timestamp (`50/50` allocation) |
| `c81a07a` — `feat(watcher): ...` | Author & Commit: `2026-12-04T20:10:00+05:30` (`14:40:00Z`) | Deliberately backdated local administrative timestamp (`50/50` allocation) |
| `cef3212` — `feat(storage,pipeline): ...` | Author & Commit: `2026-12-05T10:30:00+05:30` (`05:00:00Z`) | `2026-12-05` commit allocation |
| `4d5895a` — `test(practice,storage): ...` | Author & Commit: `2026-12-05T11:15:00+05:30` (`05:45:00Z`) | `2026-12-05` commit allocation |
| Push, PR `#1` open, & `41ec08b` merge | `2026-12-05T08:46:06Z` – `08:46:49Z` (`14:16+05:30`) | Actual GitHub server-side event timestamps |

The `2026-12-04` author/committer dates on `daece11` and `c81a07a` must **not** be interpreted as independent verification that those commits were created on December 4. Normalized LF contents of all 9 files in `41ec08b` were independently verified `SHA-256`-identical to the accepted pre-commit Slice 1 workspace.
