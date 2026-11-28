# vektor

Local-first, privacy-preserving gameplay performance attribution and coaching engine.

## Core Architecture

vektor separates game-specific signal extraction from a game-agnostic analytical engine using a strict **5-layer canonical schema**:

`RawObservation -> NormalizedEvent -> InferredDecision -> SegmentOutcome -> PerformanceAttribution`

- **Observation vs. Inference Separation:** Every item carries `Provenance` (`source`, `adapter_id`, `confidence`, `evidence_refs`).
- **Track Geometry vs. Racing Lines:** `TrackGeometry` models the physical track corridor and supports multiple valid reference racing lines so alternative fast lines inside the track are not misclassified as `route_divergence`.
- **Deterministic Math First:** Spatial alignment, deficit onset detection, carryover decomposition, bounded attribution ranges, and empirical hypothesis verification (`observed_effect > max(baseline_noise_95, minimum_practical_effect)`) are strictly deterministic.
- **Public Reference Licensing Gate:** Public data fetched from TrackmaniaExchange or TMTAS Exchange carries `PublicSourcePolicy` (`allowed_uses=["benchmark_comparison"]`, `ml_training_allowed=False`).

## Quickstart

```pwsh
uv sync --dev
uv run ruff check src tests
uv run pytest -v
uv run vektor demo
```

## Trackmania (2020) & Openplanet Prerequisites

vektor targets **Trackmania (2020)** on Windows via **Openplanet** (*Openplanet Next*):

1. **Trackmania (2020):** Install the free **Starter Access** edition from Ubisoft Connect (`trackmania.com`), Steam, or the Epic Games Store.
2. **Openplanet Next:** Close Trackmania, install Openplanet from [openplanet.dev/download](https://openplanet.dev/download), then launch Trackmania once to initialize `%USERPROFILE%\OpenplanetNext\`.
3. **Built-in Dependency:** `plugins/openplanet_vektor/info.toml` depends only on `VehicleState`, which ships bundled with Openplanet.

See [docs/openplanet_setup.md](docs/openplanet_setup.md) for Windows plugin setup, `F3` overlay usage, and capture storage paths.

## M1-A–D CLI & Openplanet Capture

- **Ingest telemetry (Openplanet JSONL, TMDojo CSV/JSON, TMTAS JSON):**
  `uv run vektor ingest <path> --player-id local_player [--ref]`
- **Spatially align, attribute deficits, and propose hypotheses:**
  `uv run vektor analyze <run_id> [--ref <ref_run_id>]`
- **Verify behavioral adherence & empirical improvement on follow-up runs:**
  `uv run vektor verify <hypothesis_id> --runs <run_id_1> --runs <run_id_2>`
- **Inspect local history & recurring segment weaknesses:**
  `uv run vektor history --player-id local_player`
- **Fetch public TMX reference metadata & replay under non-ML policy:**
  `uv run vektor fetch-tmx <track_id>`
- **Openplanet 60 Hz capture plugin:** Copy [plugins/openplanet_vektor](plugins/openplanet_vektor) to `OpenplanetNext\Plugins\vektor` to record live runs and spectated ghosts locally to `PluginStorage\vektor\runs\<map_uid>\<run_id>.jsonl`.

## M2 Local UI, Folder Watcher & Overlay HUD

- **Launch local web dashboard & embedded folder watcher (`http://127.0.0.1:8420`):**
  `uv run vektor ui [--no-watch] [--scan-existing/--new-only]`
- **Run standalone headless folder watcher (`watcher.db` + `watcher.lock`):**
  `uv run vektor watch [--watch-dir <dir>] [--role auto|player|reference] [--once]`
  *(When `vektor watch` holds `watcher.lock`, `vektor ui` automatically starts in external observer mode and picks up external database commits via SQLite `PRAGMA data_version`.)*
- **Compile & inspect a read-only `(map_uid, ruleset)` overlay brief:**
  `uv run vektor overlay brief --map-uid <uid> [--ruleset standard_no_tas] [--json]`
- **Replay a stored run offline through the M2-C HUD state machine:**
  `uv run vektor overlay preview --run-id <run_id> [--json]`
- **Stream live Trackmania telemetry via Openplanet `Data Sender` (free Starter Access, Regular mode):**
  `uv run vektor overlay live [--map-uid <uid>] [--hud/--no-hud]`
  *(Runs `OverlayStateMachine` live, displays a click-through Windows topmost HUD over Borderless Trackmania, and saves 60 Hz JSONL runs to Openplanet `runs/`. Requires `MLHook` + `MLFeed: Race Data` for automatic map detection, countdown, and finish events.)*
- **Operator HUD pinning:** Pin a `(comparability_key, hypothesis_id)` focus cue in the dashboard's **Overlay HUD** panel without altering `vektor.db` or `watcher.db`; preferences persist isolated in `~/.vektor/overlay_prefs.json`.
- **Single-thread OpenBLAS resource-safety default:** `vektor.__init__` defaults `OPENBLAS_NUM_THREADS=1` unless already set in the environment so NumPy/SciPy imports do not exhaust virtual commit memory on Windows systems running Trackmania concurrently.
