# M4 Slices 2–5 Roadmap

> **NON-AUTHORITATIVE PLANNING DOCUMENT — PLANNED / UNIMPLEMENTED / NOT AUTHORIZED ON `main`**  
> None of the classes, database tables, HTTP endpoints, CLI subcommands, UI panels, or error codes described in this document exist on merged `main` (`41ec08b`). All items below summarize the prior M4 planning specification as **Planned / Unimplemented / Not authorized**, with undecided contract specifics marked **`TBD`**. Each slice requires separate explicit authorization and acceptance before proceeding.

---

## 1. Dependency Chain

```text
[Slice 1: Fingerprints, Tombstones, OS Locks & Safe Store/Pipeline/Watcher]
    Status: IMPLEMENTED · VERIFIED (102/102 @ 41ec08b) · ACCEPTED
          │
          ▼
[Slice 2: PracticeStore & PracticeService State Machines]
    Status: PLANNED · UNIMPLEMENTED · NOT AUTHORIZED
          │
          ▼
[Slice 3: FastAPI Routes, Overlay Pin Sync & CLI Parity]
    Status: PLANNED · UNIMPLEMENTED · NOT AUTHORIZED
          │
          ▼
[Slice 4: Workstation Web UI Extensions]
    Status: PLANNED · UNIMPLEMENTED · NOT AUTHORIZED
          │
          ▼
[Slice 5: Offline & Isolated Live Trackmania E2E Acceptance]
    Status: PLANNED · UNIMPLEMENTED · NOT AUTHORIZED
```

---

## 2. Planned Slices Summary

### Slice 2 — `src/vektor/practice/` State Machines, Sessions, Curation, Cohorts & Progression
- **Status:** **Planned** · **Unimplemented** · **Not authorized**
- **Depends On:** **Slice 1** (**Accepted** at `41ec08b`)
- **Proposed Scope:**
  - Candidate modules: `src/vektor/practice/models.py`, `db.py` (`PracticeStore`), `service.py` (`PracticeService`), export updates in `src/vektor/practice/__init__.py`.
  - Candidate `practice.db` tables (beyond Slice 1's `deleted_tombstones`, `pending_deletes`, `run_curations`): `practice_sessions`, `session_runs`, `hypothesis_cohorts` (`status_sync`), `hypothesis_cohort_sessions`, `pending_pin_clears`, `pending_watcher_requeues` *(exact migration/versioning details if an earlier partial `practice.db` exists remain `TBD`)*.
  - Proposed workflows: `start_session`, `close_session`, `rename_session`, `split_session`, `assign_run_to_session`, `exclude_run`, `restore_run`, multi-stage crash-safe `delete_run` (`recorded` -> `watcher_tombstoned` -> `core_deleted` -> `source_unlinked` -> `finalized` / `citation_conflict`), two-phase `cancel_pending_delete` (`cancelling` -> Phase C1/C2), explicit audited `restore_tombstone(requeue_watcher=...)`, recovery-first `reconcile()`, multi-session `verify_staged_cohort()`, and `get_progression()`.
- **Proposed Acceptance Criteria (Required When Authorized):**
  - Unit & concurrency test suites (`test_practice_state_machines.py`, `test_practice_service.py`) proving crash recovery after every delete stage (`0..3`), `pending_testing` / `pending_verification` / `verdict_saved` cross-DB windows, `Barrier(2)` lock/exclusion races, cancellation recovery, and `restore_tombstone` contracts.
  - Full `pytest`, Ruff, and `0`-diff frozen-path gates (`m3-complete`, `0ada3b7`).

---

### Slice 3 — FastAPI Endpoints, Overlay Pin Orchestration & CLI Parity
- **Status:** **Planned** · **Unimplemented** · **Not authorized**
- **Depends On:** **Slice 2** acceptance
- **Proposed Scope:**
  - Candidate edits: `src/vektor/web/{dtos.py,projections.py,app.py,routes.py}` and `src/vektor/cli.py`.
  - Candidate endpoints/commands: `/api/sessions*`, `/api/runs/{id}/{reference,exclude,restore,cancel-delete}`, `DELETE /api/runs/{id}`, `/api/tombstones*`, `/api/hypotheses/{id}/{cohort,focus,continue,reset,staged-runs,verify-staged}`, `/api/progression`; CLI `vektor session ...`, `vektor run ...`, `vektor verify --staged`, plus `lifecycle_operation_lock` enqueue wrappers in narrator/analyze/pin handlers.
  - Proposed error mappings (`409 RUN_PENDING_DELETION`, `409 RUN_EXCLUDED`, `409 LIFECYCLE_STATE_CHANGED`, `409 RUN_TOMBSTONED`, `409 REFERENCE_IN_USE`, `409 DELETION_CANCELLING`, `503 PRACTICE_STORE_UNREADY`; exact pagination/filter parameter defaults **`TBD`**).
- **Proposed Acceptance Criteria (Required When Authorized):**
  - Integration suite (`test_practice_api_and_cli.py`) proving HTTP/CLI error distinction, `Barrier(2)` narration-vs-Stage-0 serialization (`0` diff in frozen `src/vektor/narrator/`), web upload lazy raw-hash tombstones, plus full backend `pytest`, Ruff, and frozen-path gates.

---

### Slice 4 — Workstation Web UI Extensions
- **Status:** **Planned** · **Unimplemented** · **Not authorized**
- **Depends On:** **Slice 3** acceptance
- **Proposed Scope:**
  - Candidate React components preserving `0ada3b7` / `10abb80` `vk-*` design tokens (`src/vektor/overlay/` stays at `0` diff): `frontend/src/types/vektor.ts`, `api/{client,queries}.ts`, `App.tsx`, `RunSelectorSidebar.tsx`, `RunIntakeBar.tsx`, `HypothesisWorkbench.tsx`, `WeaknessHistoryPanel.tsx`, and new `SessionProgressionPanel.tsx`.
  - Exact bundle rebuild timing for ignored `src/vektor/web/static/` during Slice 4 vs Slice 5 **`TBD`**.
- **Proposed Acceptance Criteria (Required When Authorized):**
  - Frontend tests (`PracticeLifecycle.test.tsx`, `apiClient.test.ts`), `tsc --noEmit`, `vitest --run`, Vite production build, and continuous frozen-path diff gates.

---

### Slice 5 — End-to-End Verification, Isolated Live Trackmania Acceptance & Docs
- **Status:** **Planned** · **Unimplemented** · **Not authorized**
- **Depends On:** **Slice 4** acceptance
- **Proposed Scope:**
  - Full offline suite (Ruff, `pytest`, Vitest/`tsc`/build, 4-viewport Playwright responsive audit at `1440x900`, `1280x800`, `1024x768`, `390x844`, frozen gates `0` diff).
  - Isolated live Trackmania runtime acceptance under scratch `VEKTOR_HOME` (never modifying real user `~/.vektor`), plus authoring `docs/M4_RUNTIME_ACCEPTANCE.md` (exact test map / run counts / screenshot capture policy **`TBD`** at Slice 5 launch).
- **Proposed Acceptance Criteria (Required When Authorized):**
  - Clean offline + isolated live Trackmania acceptance report before any overall **M4** acceptance decision or release tagging.
