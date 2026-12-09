# Vektor Documentation Index

Master guide to Vektor documentation aligned with merged `main` commit `41ec08b`.

---

## Subsystem Status Summary

Use the following status taxonomy consistently across the repository: **Implemented**, **Verified**, **Accepted**, **Planned**, **Unimplemented**, **Not authorized**.

| Milestone / Subsystem | Baseline Ref | Implementation Status | Verification & Acceptance | Canonical Docs |
| :--- | :--- | :--- | :--- | :--- |
| **M1 — 5-Layer Analytical Engine, Adapters & CLI** | `m1-complete` / `m3-complete` (`2bd5263`) | **Implemented** | **Verified** & **Accepted** | [Ingestion & Schema](technical/ingestion-and-schema.md), [Pipeline & Verification](technical/pipeline-and-verification.md), [M1 Acceptance](M1_ACCEPTANCE.md) |
| **M2 — React/FastAPI UI, Folder Watcher & Overlay HUD** | `m2-c-complete` (`9eaf214`), `0ada3b7` | **Implemented** | **Verified** & **Accepted** | [API & Frontend](technical/api-and-frontend.md), [Openplanet Setup](openplanet_setup.md), [M2-C Checklist](M2C_RUNTIME_ACCEPTANCE.md) |
| **M3 — Loopback Local LLM Narrator** | `m3-complete` (`2bd5263`) | **Implemented** | **Verified** & **Accepted** | [Pipeline & Verification](technical/pipeline-and-verification.md), [Configuration & Data Layout](operations/configuration-and-data-layout.md), [M3 Runtime Acceptance](M3_RUNTIME_ACCEPTANCE.md) |
| **M4 Slice 1 — Fingerprinting, Tombstones, Locks & Cascades** | `41ec08b` (`PR #1`) | **Implemented** | **Verified** (`102/102`) & **Accepted** | [Practice Lifecycle](technical/practice-lifecycle.md), [M4 Status & Slice 1](m4/M4_STATUS_AND_SLICE1.md) |
| **M4 Slices 2–5 — Practice service, HTTP and CLI, workstation, and acceptance** | Local workspace | Slices 2–4 implemented | Offline and isolated live Trackmania acceptance passed | [Runtime acceptance](M4_RUNTIME_ACCEPTANCE.md) |

---

## Documentation by Role

### 1. Project Orientation (Explanation)
- [README.md](../README.md) — Capabilities, explicit current limits, quickstart, and CLI overview.
- [PROBLEM_STATEMENT.md](../PROBLEM_STATEMENT.md) — Core problem, design principles, and explicit non-goals.
- [ARCHITECTURE.md](../ARCHITECTURE.md) — End-to-end data flows, package boundaries, lock hierarchy, and frozen paths.

### 2. Technical Reference (`docs/technical/` + Wire Formats)
- [Run Ingestion & Canonical Data Model](technical/ingestion-and-schema.md) — Openplanet / TMDojo / TMTAS ingestion, `PublicSourcePolicy`, 5-layer Pydantic schema, `comparability_key`.
- [Telemetry & Overlay Brief Formats](telemetry_format.md) — Openplanet 60 Hz JSONL, `Data Sender` capture files, and M2-C `OverlayBrief` schema.
- [Alignment, Attribution, Verification & Narrator](technical/pipeline-and-verification.md) — `TrackGeometry`, deficit/onset/carryover math, empirical `t95` verification, and M3 grounding validator.
- [Practice Lifecycle & Protection Primitives (M4 Slice 1)](technical/practice-lifecycle.md) — Telemetry SHA-256 fingerprints, fail-closed tombstones, OS locks, `delete_run()` cascades, snapshot ownership, verdict grants, watcher retry exclusions.
- [Storage & Consistency Boundaries](technical/storage-and-consistency.md) — SQLite WAL stores (`vektor.db`, `watcher.db`, `narrator.db`, `practice.db`), NPZ frames, JSON prefs, `BEGIN IMMEDIATE`, and historical `narrator.db` exception.
- [API & Frontend Architecture](technical/api-and-frontend.md) — FastAPI `create_app()`, run and practice routes under `/api`, `ErrorEnvelope`, `ProjectionService`, and React 19 UI components (`frontend/`).

### 3. Operations & Runbooks (`docs/operations/` + Setup/Troubleshooting)
- [Installation & Development Setup](operations/setup-and-development.md) — Python 3.12 / `uv`, Node/Vite frontend build, starting `ui` / `watch` / `overlay live` / local Ollama.
- [Openplanet Setup Guide (Windows)](openplanet_setup.md) — Starter Access `Data Sender` bridge, `plugins/openplanet_vektor/` junction, `F3` overlay settings.
- [CLI Reference](operations/cli-reference.md) — Exact flags and behavior for the `vektor` commands and groups.
- [Configuration & Local Data Layout](operations/configuration-and-data-layout.md) — `VEKTOR_HOME`, `VEKTOR_LLM_*`, `OPENBLAS_NUM_THREADS=1`, and directory trees.
- [Testing & Acceptance Procedures](operations/testing-and-acceptance.md) — Windows test isolation (`VEKTOR_HOME` + `--basetemp`), Ruff, frontend Vitest/`tsc`, and frozen-path diff gates.
- [Troubleshooting Guide](troubleshooting.md) — Quick index for lock, watcher, port, narrator, tombstone, and Windows disk/temp errors.
- [Data Deletion, Backups & Recovery Runbook](operations/deletion-backup-and-recovery.md) — Soft exclusion vs hard deletion impact, mandatory backup workflow, crash recovery, and rollback constraints.
- [Known Limitations & Failure Modes](operations/limitations-and-failure-modes.md) — GPU/VRAM headroom, `.Replay.Gbx` limits, mocked public clients, and Slice 1 vs Slices 2–5 bounds.

### 4. M4 Program Status & Historical Acceptance Archives
- [M4 Status & Slice 1 Acceptance (`41ec08b`)](m4/M4_STATUS_AND_SLICE1.md) — Scope, PR `#1` commits, `102/102` post-merge verification, timestamp provenance caveat.
- [M4 runtime acceptance](M4_RUNTIME_ACCEPTANCE.md) — Offline checks and the isolated live Trackmania evidence.
- [Original M4 Slices 2–5 roadmap](m4/SLICES_2_TO_5_ROADMAP.md) — Slice dependencies and planned acceptance criteria.
- [M1 Acceptance Record](M1_ACCEPTANCE.md) · [M2-C Runtime Acceptance Checklist](M2C_RUNTIME_ACCEPTANCE.md) · [M3 Local Runtime Acceptance](M3_RUNTIME_ACCEPTANCE.md)
