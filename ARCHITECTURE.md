# Vektor System Architecture

This document records the runtime architecture at `41ec08b` (M1–M3 and M4 Slice 1). For the current practice workflows and verification, see [storage and consistency](docs/technical/storage-and-consistency.md) and [M4 runtime acceptance](docs/M4_RUNTIME_ACCEPTANCE.md).

---

## 1. High-Level Component Boundaries & Data Flow

```text
  External Capture / Imports                        Core Analytical Engine (M1)
  ──────────────────────────                        ───────────────────────────
  Openplanet (main.as / DataSender)                 ingest.py / public_refs.py
  TMDojo CSV/JSON · TMTAS JSON    ───► vektor.pipeline.ingest_run()
  vektor ingest / POST /api/runs/ingest     │
  TelemetryWatcherService (watcher.db) ─────┤  [1] check_ingestion_tombstone (practice.db ro)
                                            │  [2] assert_runs_not_deleting  (practice.db ro)
                                            ▼
                                      LocalRunStore (vektor.db + observations/*.npz)
                                            │
         ┌──────────────────────────────────┼──────────────────────────────────┐
         ▼                                  ▼                                  ▼
  analyze_run_against_references()    verify_hypothesis_on_runs()        compile_overlay_brief()
  - alignment/ (TrackGeometry)        - loop.py (evaluate_hypothesis)    - overlay/compiler.py
  - attribution/ (detectors,engine)   - _claim_verified_verdict_issuer   - OverlayPrefsStore
  - coaching/ (composer)              - _hypothesis_verification_basis   - zero per-frame HTTP
         │                                  │                                  │
         ▼                                  ▼                                  ▼
  attributions + hypotheses +         SUPPORTED / REFUTED /              GET /api/overlay/brief
  track_snapshots (vektor.db)         INCONCLUSIVE / NOT_EXECUTED        + overlay_prefs.json
         │                                  │
         └──────────────┬───────────────────┘
                        ▼
               FastAPI (web/app.py + web/routes.py) ◄──── React 19 SPA (frontend/)
                        │     ▲
                        ▼     │ PRAGMA data_version polling
               ProjectionService (web/projections.py)
                        │
                        ▼ (explicit manual trigger only)
               NarratorService -> NarratorWorkerService -> Loopback LLM (narrator.db)
```

---

## 2. Module Ownership & Freeze Boundaries

| Package / Path | Role | Baseline Status | Freeze / Modification Status |
| :--- | :--- | :--- | :--- |
| [`src/vektor/core/`](src/vektor/core) | 5-layer Pydantic models & `AdapterRegistry` | M1 (`m3-complete`) | **Implemented / Verified / Frozen** (`0` diff vs `m3-complete`) |
| [`src/vektor/adapters/`](src/vektor/adapters) | Trackmania ingest, synthetic & public TMX/TMTAS clients | M1 (`m3-complete`) | **Implemented / Verified / Frozen** |
| [`src/vektor/alignment/`](src/vektor/alignment) | `TrackGeometry`, `ReferenceLine`, spatial alignment, segments | M1 (`m3-complete`) | **Implemented / Verified / Frozen** |
| [`src/vektor/attribution/`](src/vektor/attribution) | Deficit detectors, onset, carryover, factor attribution | M1 (`m3-complete`) | **Implemented / Verified / Frozen** |
| [`src/vektor/coaching/`](src/vektor/coaching) | Hypothesis statement & drill composer | M1 (`m3-complete`) | **Implemented / Verified / Frozen** |
| [`src/vektor/hypothesis/`](src/vektor/hypothesis) | Empirical `evaluate_hypothesis()` baseline-noise verifier | M1 (`m3-complete`) | **Implemented / Verified / Frozen** |
| [`src/vektor/narrator/`](src/vektor/narrator) | Loopback LLM client, prompt builder, grounding validator, worker | M3 (`m3-complete`) | **Implemented / Verified / Frozen** |
| [`plugins/openplanet_vektor/`](plugins/openplanet_vektor) | AngelScript 60 Hz capture & HUD plugin (`info.toml`, `.as`) | M1/M2-C (`m3-complete`) | **Implemented / Frozen** (`main.as`/`overlay.as` live-checked in M3) |
| [`src/vektor/watcher/`](src/vektor/watcher) (`locking.py`, `readiness.py`) | Process lockfile & capture readiness probing | M2-B (`m3-complete`) | **Implemented / Verified / Frozen** |
| [`src/vektor/overlay/`](src/vektor/overlay) | Brief compiler, `DataSender` client, HUD state machine & window | M2-C (`0ada3b7`) | **Implemented / Verified / Frozen** (`0` diff vs `0ada3b7`) |
| [`src/vektor/practice/`](src/vektor/practice) | Telemetry fingerprinting, `deleted_tombstones` gates, OS locks | **M4 Slice 1** (`41ec08b`) | **Implemented / Verified / Accepted** |
| [`src/vektor/storage/store.py`](src/vektor/storage/store.py) | `LocalRunStore`, deletion cascades, snapshot ownership, verdict grants | M1 + **M4 Slice 1** | **Implemented / Verified / Accepted** (zero `vektor.db` DDL changes) |
| [`src/vektor/pipeline.py`](src/vektor/pipeline.py) | `ingest_run`, `analyze_run_against_references`, `verify_hypothesis_on_runs` | M1 + **M4 Slice 1** | **Implemented / Verified / Accepted** |
| [`src/vektor/watcher/`](src/vektor/watcher) (`db.py`, `service.py`) | Receipt retry tombstone exclusion & `deleting` ref skip | M2-B + **M4 Slice 1** | **Implemented / Verified / Accepted** |
| [`src/vektor/web/`](src/vektor/web) & [`frontend/`](frontend) | FastAPI REST/SPA server (`0.4.0-m3`) & React 19 UI (`v0.2.0`) | M2/M3 (`0ada3b7`) | **Implemented / Verified** (M4 practice UI/routes **Unimplemented**) |
| [`src/vektor/cli.py`](src/vektor/cli.py) | Typer CLI (`10` commands/subgroups) | M1–M3 (`m3-complete`) | **Implemented / Verified** (M4 CLI commands **Unimplemented**) |

---

## 3. Core Architectural Guarantees

1. **Deterministic Math Before Language Models:** All segment bounds, deficit ranges (`low <= median <= high`), onset coordinates, and hypothesis verdicts are computed deterministically. The M3 narrator runs strictly on explicit user command (`vektor narrate` or Web UI) over loopback HTTP and is blocked by `NarratorValidator` from altering verdicts or introducing ungrounded numbers.
2. **Observation vs. Inference & Provenance Separation:** Every model from `RawObservation` through `CoachingHypothesis` carries `Provenance` (`source`, `adapter_id`, `confidence`, `evidence_refs`). Track centerline geometry (`TrackGeometry`) is modeled independently of racing lines (`ReferenceLine`) so valid alternative lines inside the corridor are not misclassified as `route_divergence`.
3. **Strict Comparability Context Isolation:** `RunContext.comparability_key()` hashes `(game, category, ruleset, map_or_seed, patch, timing_method)` into a 16-char digest. Player runs, references, snapshots, hypotheses, overlay briefs (`standard_no_tas` vs `tas`), and deletion tombstones (other than global `run_id` matches) never bleed across comparability keys.
4. **Cross-Thread & Cross-Process Concurrency Control (M4 Slice 1):**
   - Lock DAG order is strictly `delete_execution_lock` -> `lifecycle_operation_lock` -> SQLite `BEGIN IMMEDIATE` (runtime-enforced in [`src/vektor/practice/tombstones.py`](src/vektor/practice/tombstones.py)).
   - Heavy numerical alignment executes outside locks, followed by pre-commit revalidation of run/reference/hypothesis digests and deletion fences under `lifecycle_operation_lock`.
   - Terminal hypothesis verdicts (`SUPPORTED`, `REFUTED`, `INCONCLUSIVE`, `NOT_EXECUTED`) cannot be written directly via `transition_hypothesis_status()` or unauthenticated `save_hypothesis()` calls; they require a one-shot closure-scoped `_VerifiedVerdictGrant` issued inside `verify_hypothesis_on_runs()`.
5. **Process Isolation Across Daemons:** Single-owner file locks protect `~/.vektor/watcher.lock` (so standalone `vektor watch` and `vektor ui` never race on file intake) and `~/.vektor/narrator.lock` (so temporary CLI workers and the persistent UI narrator worker never process jobs concurrently).

---

## 4. Deep-Dive Reference Pages

- [Ingestion & 5-Layer Schema](docs/technical/ingestion-and-schema.md)
- [Analytical Pipeline, Verification & Narrator](docs/technical/pipeline-and-verification.md)
- [Practice Lifecycle, Tombstones & Locking (Slice 1)](docs/technical/practice-lifecycle.md)
- [Storage, SQLite/NPZ & Consistency Boundaries](docs/technical/storage-and-consistency.md)
- [FastAPI & React Frontend Architecture](docs/technical/api-and-frontend.md)
- [M4 Slice 1 Status & Evidence](docs/m4/M4_STATUS_AND_SLICE1.md)
