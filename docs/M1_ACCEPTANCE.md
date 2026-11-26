# RunLens Milestone 1 (M1-A – M1-D) Acceptance & Freeze Record

**Status:** `ACCEPTED / FROZEN` (2026-11-26)  
**Scope:** Local-first, deterministic 5-layer gameplay performance attribution and falsifiable coaching engine proved end-to-end on Trackmania (2020) single-player time trials (`M1-A` through `M1-D`).

---

## 1. Exact Verification Commands & Observed Results

> **Environment Note:** On this Windows runner, `%LOCALAPPDATA%\Temp` raised `[WinError 5] Access is denied` for `pytest` `tmp_path`, so `TEMP` and `TMP` were set to `D:\tmp` for test runs.

| Check | Exact Command | Observed Result |
| :--- | :--- | :--- |
| **Lint** | `.venv\Scripts\ruff.exe check src tests` | **Exit 0** — `All checks passed!` |
| **Test Suite & Coverage** | `$env:TEMP="D:\tmp"; $env:TMP="D:\tmp"; .venv\Scripts\pytest.exe -v --cov=runlens --cov-report=term-missing` | **Exit 0** — `33 passed in 77.37s`, **94% total coverage** (`2272` stmts, `142` missed) |
| **Synthetic Closed-Loop Demo** | `.venv\Scripts\runlens.exe demo` | **Exit 0** — `+800 ms` gap, `"Most supported explanation"`, bounded `[396–431 ms]` deficit, onset `s=242.0 m`, `SUPPORTED` verdict (`3 / 3` adhered, `414.5 ms` gain vs `50.68 ms` empirical 95% baseline noise) |
| **Plugin Manifest Check** | `.venv\Scripts\python.exe -c "import tomllib, pathlib; tomllib.loads(pathlib.Path('plugins/openplanet_runlens/info.toml').read_text()); print('info.toml valid')"` | **Exit 0** — `info.toml valid` |

---

## 2. Requirements-to-Evidence Matrix

| Requirement | Implementation | Test / Verification | Status & Evidence |
| :--- | :--- | :--- | :--- |
| **5-layer schema & comparability isolation** | [schema.py](file:///D:/project/src/runlens/core/schema.py), [adapter.py](file:///D:/project/src/runlens/core/adapter.py) | [test_schema.py](file:///D:/project/tests/unit/test_schema.py) (`4 passed`), [test_hypothesis_loop.py](file:///D:/project/tests/unit/test_hypothesis_loop.py) | **PASS** (`99%` cov). Provenance, `InferredDecision`, `low <= median <= high`, `delta_le`, `comparability_key` verified. |
| **TrackGeometry vs. valid racing lines** | [track_geometry.py](file:///D:/project/src/runlens/alignment/track_geometry.py), [spatial.py](file:///D:/project/src/runlens/alignment/spatial.py), [segments.py](file:///D:/project/src/runlens/alignment/segments.py) | [test_track_geometry_and_alignment.py](file:///D:/project/tests/unit/test_track_geometry_and_alignment.py) (`6 passed`) | **PASS.** Alt fast line matches `ReferenceLine`; horizontal XZ `route_divergence` (`4.0 m` margin), DNF coverage, `.seq` safety, arc-length surface mapping verified. |
| **Lean 3-type Trackmania decisions & events** | [adapter.py](file:///D:/project/src/runlens/adapters/trackmania/adapter.py) | [test_m1a_end_to_end.py](file:///D:/project/tests/integration/test_m1a_end_to_end.py), [test_attribution.py](file:///D:/project/tests/unit/test_attribution.py) | **PASS** (`96%` cov). Only `braking_decision`, `line_decision` (turn-oriented), `throttle_decision`; braking wall impacts detected. |
| **Ranked hypothesis attribution & onset/carryover** | [detectors.py](file:///D:/project/src/runlens/attribution/detectors.py), [engine.py](file:///D:/project/src/runlens/attribution/engine.py), [composer.py](file:///D:/project/src/runlens/coaching/composer.py) | [test_attribution.py](file:///D:/project/tests/unit/test_attribution.py) (`4 passed`), `runlens demo` | **PASS.** `"Most supported explanation"`, `[low–high ms]` bounds, upstream onset (`s=242.0 m`), carryover split, matched-line filtering verified. |
| **Empirical baseline-noise hypothesis loop** | [loop.py](file:///D:/project/src/runlens/hypothesis/loop.py) | [test_hypothesis_loop.py](file:///D:/project/tests/unit/test_hypothesis_loop.py) (`4 passed`) | **PASS** (`95%` cov). `t95` + `small_sample_fallback`, `SUPPORTED`/`NOT_EXECUTED`/`REFUTED`/`INCONCLUSIVE`, and `exit_speed_preserved` guard verified. |
| **Lossless local SQLite + NPZ storage & snapshots** | [store.py](file:///D:/project/src/runlens/storage/store.py), [pipeline.py](file:///D:/project/src/runlens/pipeline.py) | [test_storage_and_pipeline.py](file:///D:/project/tests/unit/test_storage_and_pipeline.py) (`4 passed`) | **PASS** (`95%` cov). Lossless round-trip (`heading`, `up`, custom keys, per-frame provenance), sanitized filenames, `track_snapshots` verified. |
| **CLI end-to-end (`demo`, `ingest`, `analyze`, `verify`, `history`)** | [cli.py](file:///D:/project/src/runlens/cli.py), [pipeline.py](file:///D:/project/src/runlens/pipeline.py) | [test_storage_and_pipeline.py](file:///D:/project/tests/unit/test_storage_and_pipeline.py), [test_m1a_end_to_end.py](file:///D:/project/tests/integration/test_m1a_end_to_end.py), `runlens demo` | **PASS** (`96%` CLI cov). Full `ingest --map-uid --ruleset` -> `analyze` -> `verify` -> `history` round-trip verified. |
| **M1-B real telemetry ingestion** | [ingest.py](file:///D:/project/src/runlens/adapters/trackmania/ingest.py) | [test_trackmania_ingest.py](file:///D:/project/tests/unit/test_trackmania_ingest.py) (`5 passed`) | **PASS.** Openplanet JSONL/JSON, TMDojo 23-field CSV/JSON, `tmtas.exchange` TAS isolation, and cross-format `analyze` parity verified. |
| **M1-C Openplanet 60 Hz capture plugin** | [info.toml](file:///D:/project/plugins/openplanet_runlens/info.toml), [main.as](file:///D:/project/plugins/openplanet_runlens/main.as) | `tomllib` manifest validation + static code review | **STATIC PASS / UNTESTED IN LIVE GAME.** Verified structurally; requires live Trackmania + Openplanet runtime for execution proof. |
| **M1-D public references, licensing & GBX probe** | [public_refs.py](file:///D:/project/src/runlens/adapters/trackmania/public_refs.py), [cli.py](file:///D:/project/src/runlens/cli.py) | [test_public_refs.py](file:///D:/project/tests/unit/test_public_refs.py) (`4 passed`) | **PASS (Mocked HTTP).** TMX/TMTAS clients (`httpx.MockTransport`), `PublicSourcePolicy` (`ml_training_allowed=False`), GBX header inspector verified. |

---

## 3. Explicit M1 Limitations & Boundaries

- **M1-C Live-Runtime Limitation:** [plugins/openplanet_runlens/main.as](file:///D:/project/plugins/openplanet_runlens/main.as) is **STATIC PASS / UNTESTED IN LIVE GAME**. No Trackmania 2020 or Openplanet Next process ran in this environment; AngelScript syntax, `PlaygroundClientScriptAPI.GameTime - vis.RaceStartTime`, `EUISequence::Finish` stopping, and 60 Hz JSONL output require manual verification inside Openplanet Next before relying on live captures.
- **M1-D Network & Binary Replay Limitation:** [public_refs.py](file:///D:/project/src/runlens/adapters/trackmania/public_refs.py) was verified via `httpx.MockTransport` (**PASS (Mocked HTTP)**), not live `trackmania.exchange` / `tmtas.exchange` HTTP calls. `inspect_gbx_header` extracts GBX metadata/XML headers only and marks TM2020 `0x0309201D` frame extraction unsupported (`telemetry_extraction_supported=False`).
- **Accepted M1 Minors (Non-Blocking):** Generic `AxisConfig`/non-driving decoupling in `alignment/`/`attribution/`/`hypothesis/`, `CoachingHypothesis` gain-bound constructor validation, schema-level `PublicSourcePolicy` enforcement, carryover drill refinement, baseline timestamp filtering (`created_at <= player_run.created_at`), `brake_onset_rel_m` weighting, synthetic Turn 2 penalty modeling, and `fetch-tmx` policy recording when no replay ID exists.

---

## 4. Explicitly Deferred M2+ Scope

- React/TypeScript web UI dashboard
- Background file-watcher daemon / Windows tray application
- Live in-game overlay
- Local LLM coaching narrator (`Ollama` / `llama.cpp`)
- C# `.NET` `GBX.NET` sidecar for full binary `.Replay.Gbx` frame extraction
- VOD / computer-vision signal extraction
- Additional game adapters (e.g., Celeste, Hades, CS2) and multi-lap / multiplayer modes
