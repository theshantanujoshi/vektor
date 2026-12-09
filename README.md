# vektor

Local-first, privacy-preserving 5-layer gameplay performance attribution and falsifiable coaching engine.

Vektor converts raw telemetry into bounded causal explanations (`PerformanceAttribution`) and empirical behavioral experiments (`CoachingHypothesis`) evaluated strictly deterministically against baseline empirical noise—before optional local-only LLM phrasing is layered on top.

> **Release history and workspace status**
> - **M1–M3 (`m3-complete`):** **Implemented**, **Verified**, **Accepted** (5-layer analytical engine, Trackmania 2020 adapters, SQLite+NPZ storage, FastAPI + React UI, folder watcher, Openplanet / `Data Sender` HUD overlay, loopback LLM narrator).
> - **M4 Slice 1 (Practice Lifecycle Foundation):** **Implemented**, **Verified**, **Accepted** (`41ec08b` — canonical telemetry fingerprinting, fail-closed deletion tombstones, OS-backed lifecycle locks, cascade/snapshot ownership rules, terminal-verdict guards, watcher `deleted_by_operator` retry exclusion).
> - **M4:** Practice sessions, cohorts, staged deletion, pin recovery, HTTP and CLI workflows, and the Practice workstation are implemented in this workspace. **Offline and isolated live acceptance passed.** [Runtime acceptance](docs/M4_RUNTIME_ACCEPTANCE.md)

---

## Key Capabilities & Explicit Limitations

### What Is Implemented & Verified Today
- **Deterministic 5-Layer Analytical Engine (M1):** Spatial alignment separating physical `TrackGeometry` corridors from multiple valid `ReferenceLine` paths (`spatial.py`), deficit/onset/carryover detectors, bounded `[low–high ms]` attributions, and empirical `t95` hypothesis verification (`evaluate_hypothesis()`).
- **Local Dashboard, Watcher & Overlay HUD (M2):** FastAPI backend + React 19 / TypeScript SPA (`frontend/`), debounced telemetry folder watcher (`watcher.db` + `watcher.lock`), `OverlayBrief` compiler, offline preview, and live `Data Sender` bridge (`127.0.0.1:28765`) with click-through Windows topmost HUD.
- **Local Loopback LLM Coaching Narrator (M3):** Async SQLite-backed worker (`narrator.db` + `narrator.lock`) targeting local OpenAI-compatible servers (default `http://127.0.0.1:11434/v1`), strict loopback guard (`allow_remote=False`), non-streaming structured JSON outputs (`stream=False`), and deterministic numeric/verdict grounding validation with bounded single repair retry.
- **Run Lifecycle Integrity Primitives (M4 Slice 1):** `vektor.practice` canonical telemetry SHA-256 fingerprinting and fail-closed `practice.db` deletion tombstones, `delete_execution_lock` -> `lifecycle_operation_lock` OS byte-range locking, transactional `delete_run()` cascades & snapshot ownership protection, `_claim_verified_verdict_issuer()` terminal verdict protection, and watcher `deleted_by_operator` retry exclusion.
- **Practice Workstation (M4):** The Practice workspace manages sessions, run curation, deletion recovery, progression, and staged hypothesis cohorts. The CLI exposes the same workflows for local automation. [CLI reference](docs/operations/cli-reference.md)

### Explicit Limitations Today
- **Target game & modes:** Trackmania (2020) single-player time trials via Openplanet (`main.as` / `Data Sender`), TMDojo CSV/JSON, and TMTAS JSON. Binary `.Replay.Gbx` frame extraction is unsupported (`telemetry_extraction_supported=False`).
- **Unsigned Openplanet plugin vs. Starter Access:** Native [`plugins/openplanet_vektor/`](plugins/openplanet_vektor) requires Openplanet Developer Signature Mode; $0 Starter Access users should use signed **Data Sender** with `vektor overlay live` ([docs/openplanet_setup.md](docs/openplanet_setup.md)).
- **Public exchange clients:** TMX / TMTAS clients were test-verified under `httpx.MockTransport`, not live external exchange traffic ([docs/M1_ACCEPTANCE.md](docs/M1_ACCEPTANCE.md)).

---

## Quickstart

```powershell
# 1. Install Python dependencies (Python 3.12 required)
uv sync --dev

# 2. Verify lint & isolated synthetic demo
uv run ruff check src tests
$env:VEKTOR_HOME = "<writable-scratch-dir>\vektor_demo"
uv run vektor demo
```

### Running the Full Test Suite Safely (Windows Isolation)

Always isolate `VEKTOR_HOME` and `--basetemp` onto a writable directory with free disk space so tests never touch your real `~/.vektor` directory or fill the system drive:

```powershell
$env:VEKTOR_HOME = "<writable-drive>\tmp\vektor_test_home"
New-Item -ItemType Directory -Force -Path $env:VEKTOR_HOME | Out-Null
.\.venv\Scripts\python.exe -m pytest tests -v --basetemp="<writable-drive>\tmp\pytest_tmp"
```

See [docs/operations/testing-and-acceptance.md](docs/operations/testing-and-acceptance.md) for frontend Vitest/Vite verification and frozen-path diff gates.

---

## Core Entrypoints (`main` @ `41ec08b`)

| Workflow | Command | Details |
| :--- | :--- | :--- |
| Synthetic closed-loop demo | `uv run vektor demo` | [CLI Reference](docs/operations/cli-reference.md) |
| Ingest telemetry capture | `uv run vektor ingest <path> --player-id local_player [--ref]` | [CLI Reference](docs/operations/cli-reference.md) |
| Analyze / verify / history | `uv run vektor analyze <run_id>`, `vektor verify`, `vektor history` | [Pipeline & Verification](docs/technical/pipeline-and-verification.md) |
| Fetch TMX metadata / replay | `uv run vektor fetch-tmx <track_id>` | [Ingestion & Schema](docs/technical/ingestion-and-schema.md) |
| Launch UI & embedded watcher | `uv run vektor ui [--no-watch] [--no-open]` | [API & Frontend](docs/technical/api-and-frontend.md) |
| Standalone folder watcher | `uv run vektor watch [--watch-dir <dir>] [--once]` | [Openplanet Setup](docs/openplanet_setup.md) |
| Overlay HUD & Data Sender | `uv run vektor overlay {brief\|preview\|live}` | [Openplanet Setup](docs/openplanet_setup.md) |
| Local LLM narrator | `uv run vektor narrate {check\|run\|hypothesis\|status}` | [Configuration & Data Layout](docs/operations/configuration-and-data-layout.md) |

---

## Documentation Map

- **Project Orientation:** [PROBLEM_STATEMENT.md](PROBLEM_STATEMENT.md) · [ARCHITECTURE.md](ARCHITECTURE.md) · [docs/README.md](docs/README.md)
- M4 status and verification [Runtime acceptance](docs/M4_RUNTIME_ACCEPTANCE.md) · [Slice 1 acceptance](docs/m4/M4_STATUS_AND_SLICE1.md) · [Original roadmap](docs/m4/SLICES_2_TO_5_ROADMAP.md)
- **Technical Deep Dives:** [Ingestion & Schema](docs/technical/ingestion-and-schema.md) · [Pipeline & Verification](docs/technical/pipeline-and-verification.md) · [Practice Lifecycle](docs/technical/practice-lifecycle.md) · [Storage & Consistency](docs/technical/storage-and-consistency.md) · [API & Frontend](docs/technical/api-and-frontend.md) · [Telemetry & Brief Format](docs/telemetry_format.md)
- **Operations & Runbooks:** [Setup & Development](docs/operations/setup-and-development.md) · [CLI Reference](docs/operations/cli-reference.md) · [Configuration & Data Layout](docs/operations/configuration-and-data-layout.md) · [Testing & Acceptance](docs/operations/testing-and-acceptance.md) · [Deletion, Backup & Recovery](docs/operations/deletion-backup-and-recovery.md) · [Troubleshooting](docs/troubleshooting.md) · [Known Limitations](docs/operations/limitations-and-failure-modes.md)
- **Historical Milestone Records:** [M1 Acceptance](docs/M1_ACCEPTANCE.md) · [M2-C Checklist](docs/M2C_RUNTIME_ACCEPTANCE.md) · [M3 Runtime Acceptance](docs/M3_RUNTIME_ACCEPTANCE.md)
