# Known Limitations & Failure Modes

Verified operational boundaries on merged `main` (`41ec08b`).

---

## 1. Platform, Hardware & Concurrency Limits

- **Windows VRAM Tightness (M3 Live Check):** On a `4,096 MiB` RTX 3050 laptop GPU running Trackmania (2020) alongside `qwen2.5:1.5b` (`Q4_K_M`, `CONTEXT=4096`), concurrent narrator generation left `~200 MiB` free VRAM (`3,763 MiB / 4,096 MiB`; [M3 Runtime Acceptance](../M3_RUNTIME_ACCEPTANCE.md)). Larger models or un-throttled BLAS threads risk OOM. Vektor sets `OPENBLAS_NUM_THREADS=1` by default in [`src/vektor/__init__.py`](../../src/vektor/__init__.py) to limit virtual commit pressure.
- **C: / System-Drive Temp Exhaustion:** Large pytest runs (default `tmp_path` locations on system volume) or user data captures can exhaust tight OS volumes (`OSError: [Errno 28] No space left on device` / `sqlite3.OperationalError: database or disk is full`). Route `VEKTOR_HOME` and `--basetemp` to a high-free-space drive during testing ([Testing & Acceptance](testing-and-acceptance.md)).
- **SQLite Single-Writer Lock Contention:** Concurrent multi-process operations contend through WAL `busy_timeout=15000` (`15s`) and `.practice_lifecycle.lock` / `.practice_delete_exec.lock` (`timeout_s=15.0`). Long-running stalls beyond 15s fail cleanly with `TimeoutError` or `sqlite3.OperationalError`.
- **Small Local Model Repetition:** In M3 runtime checks, `qwen2.5:1.5b` occasionally repeated sentences inside prose summary fields while preserving grounded numeric targets and deterministic verdicts.

---

## 2. Game Integration & Format Limits

- **Binary `.Replay.Gbx` Frame Extraction Unsupported:** `inspect_gbx_header()` parses Trackmania container metadata and XML headers only (`telemetry_extraction_supported=False`). Extracting telemetry directly from `.Replay.Gbx` requires a capture source (`main.as`, `Data Sender` live bridge, TMDojo, or TMTAS exports).
- **Openplanet Signature Mode Split:** Loading [`plugins/openplanet_vektor/`](../../plugins/openplanet_vektor) directly requires Openplanet Developer Signature Mode; $0 Starter Access requires `Data Sender` (`127.0.0.1:28765`, Borderless Windowed Trackmania, optional `MLHook` + `MLFeed: Race Data`).
- **Trackmania Single-Player Time Trials Only:** Multi-lap endurance modes, multiplayer server lobbies, VOD computer vision, and other games have no adapters implemented yet despite the generic `CanonicalRun` schema.
- **Public TMX/TMTAS Exchange Network Tests Mocked:** `public_refs.py` test coverage uses `httpx.MockTransport`; upstream exchange API format changes are not caught by offline test runs.

---

## 3. Lifecycle & Unimplemented M4 Surface Limits

- **M4 Feature Scope Gap:** Only Slice 1 low-level primitives (`vektor.practice`, store cascades, pipeline/watcher guards) exist on `main`. Operator workflows for session grouping, soft-exclude UI buttons, interactive tombstones UI, `PracticeService.reconcile()`, and progression charts remain **Unimplemented** and **Not authorized** ([M4 Status & Slice 1](../m4/M4_STATUS_AND_SLICE1.md)).
- **Fail-Closed Partial `practice.db`:** If an external tool creates an empty/uninitialized `practice.db` missing `deleted_tombstones`, `pending_deletes`, or `run_curations`, ingestion and analysis fail closed with `TombstoneReadinessError` rather than risking deleted-run resurrection.
- **Single-Process Lock Ownership Constraints:** While standalone `vektor watch` runs, `vektor ui` switches to `external` observer mode (`409 WATCHER_EXTERNAL` on pause/resume/rescan endpoints).
