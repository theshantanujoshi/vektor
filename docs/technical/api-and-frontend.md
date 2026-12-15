# HTTP API and workstation

The local UI server listens on `127.0.0.1:8420` by default. Its interactive reference is at `/api/docs`, and its OpenAPI document is at `/api/openapi.json`. The OpenAPI version field identifies the server schema. The workstation serves a React bundle built by Vite. [Application factory](../../src/vektor/web/app.py) · [Setup](../operations/setup-and-development.md)

## Runs and analysis

Paths in the tables are relative to `/api`.

| Method and path | Purpose |
| --- | --- |
| `GET /health` | Report data directory, supported games and whether the SPA is built. |
| `GET /runs` | List runs and comparability groups. Accepts filters for comparability, player and reference role. Run summaries include curation status and the inferred wall-impact count. |
| `GET /runs/{run_id}` | Return context, events, decisions and the outcome of a stored run. |
| `POST /runs/ingest` | Upload telemetry as multipart `file` with optional metadata fields. The default application limit is 50 MiB. Supported extensions are `.jsonl`, `.ndjson`, `.csv` and `.json`. |
| `POST /runs/synthetic-seed` | Add deterministic sample runs for the requested scenario. |
| `POST /runs/{run_id}/analyze` | Persist analysis, attributions, generated hypotheses and a track snapshot. The request can specify `reference_run_ids`. |
| `GET /runs/{run_id}/projection` | Return the run, optional track and aligned series, segment outcomes, attributions and hypotheses. `step_m` controls output sampling. |
| `GET /hypotheses` | List stored hypotheses, optionally filtered by comparison group and status. |
| `POST /hypotheses/{hypothesis_id}/verify` | Evaluate an explicit list of follow-up runs. |
| `GET /history/weaknesses` and `GET /public-sources` | Return recurring factors and recorded benchmark-use policy. |

[Run and analysis routes](../../src/vektor/web/routes.py) · [Response schemas](../../src/vektor/web/dtos.py)

## Practice sessions, curation and cohorts

| Resource | Methods and operations |
| --- | --- |
| `/sessions` and `/sessions/{session_id}` | List and start sessions using `GET` and `POST` on the collection. Read a session and its run IDs with `GET` on the item, or edit it with `PATCH`. |
| `/sessions/backfill` and session actions | Use `POST` to backfill unassigned runs. Use `POST` on `/sessions/{session_id}/close`, `/split` or `/assign` to change session membership or status. |
| `/runs/{run_id}` and run actions | Use `DELETE` on the run with optional `force`, `delete_source_file` and `reason` query parameters. Read `/curation` with `GET`. Use `POST` on `/exclude`, `/restore`, `/reference`, `/cancel-delete` and `/resolve-delete`. Resolution accepts an `action` and `reason`. |
| `/tombstones` | List records and any pending stages with `GET`. Use `POST /tombstones/{tombstone_id}/restore` with a reason and optional `requeue_watcher`. |
| `/hypotheses/{hypothesis_id}/cohort` | Read or start the cohort with `GET` or `POST`. Link or unlink a session with `POST` or `DELETE` on `/cohort/sessions/{session_id}`. Acknowledge a recovered terminal verdict with `POST` on `/cohort/acknowledge`. |
| Hypothesis actions | Use `POST` on `/focus`, `/continue` and `/reset`. Read or edit `/staged-runs` with `GET` or `POST`. Verify with `POST` on `/verify-staged`, optionally scoped by the `only_session_id` query parameter. These paths are under `/hypotheses/{hypothesis_id}`. |
| `GET /progression` | Return eligible runs and personal-best history for `player_id` and `comparability_key`. |

[Practice router and request bodies](../../src/vektor/web/practice_routes.py) · [Practice lifecycle](practice-lifecycle.md)

## Watcher, HUD and narrator

| Service | Methods and operations |
| --- | --- |
| Capture watcher | `GET /watcher/status`, `POST /watcher/sources`, `PATCH` or `DELETE /watcher/sources/{source_id}`, and `POST` on `/watcher/pause`, `/resume`, `/rescan` and `/receipts/retry` under the watcher prefix. |
| Overlay | `GET /overlay/brief` compiles the map context, `GET /overlay/prefs` reads preferences, `POST /overlay/pin` pins or clears a focus, and `GET /overlay/preview/{run_id}` replays a stored capture. |
| Narrator | `GET /narrator/status` probes configuration, and `PATCH /narrator/config` updates preferences. Use `POST /runs/{run_id}/narrate` or `POST /hypotheses/{hypothesis_id}/narrate` to enqueue. Use the corresponding `GET .../narrations` collection or `GET /narrations/{narration_id}` to read results. |

[Watcher, overlay and narrator routes](../../src/vektor/web/routes.py)

Application errors use an envelope with `error.code`, `error.message` and `error.details`. Lifecycle conflicts return HTTP 409, with codes such as `RUN_PENDING_DELETION`, `RUN_EXCLUDED` and `REFERENCE_IN_USE`. An unavailable practice store returns HTTP 503. Use the OpenAPI operations for field shapes and defaults. [Error mapping](../../src/vektor/web/practice_routes.py) · [Server handlers](../../src/vektor/web/app.py)

## How the React app uses the API

The FastAPI server (`version="0.4.0-m3"`) configures SQLite WAL mode on `vektor.db` at startup in [`create_app()`](../../src/vektor/web/app.py), exposes `53` concrete `/api/*` paths (`59` HTTP operations), and returns a JSON `404` (`NOT_FOUND`) error envelope for unknown `/api/*` routes.

The React workstation provides **Lap review**, **Track & telemetry**, **Attributions**, **Hypotheses**, **Practice**, and **History & Licensing**. **Lap review** and **Track & telemetry** place [`RunIntakeBar`](../../frontend/src/components/RunIntakeBar.tsx) above the map and synchronized telemetry traces: showing **Finish time** (or **Elapsed · unfinished**), the matched comparison reference, a **Review segment** shortcut to the top-ranked attribution, trace resolution controls (`1 m`, `2 m`, `5 m`), the **Import a capture** upload drawer (`.jsonl`, `.ndjson`, `.csv`, `.json`), **Try sample runs**, and collapsible **Capture details** (`Run ID`, `Map UID`, `Samples`). The **Lap library** sidebar filters by map/ruleset and search query (`run_id`, `player_id`, or map name/UID), ordering runs by capture time with formatted finish times, capture timestamps, and status badges (`Analyzed`, `DNF`, `No-ML`). [`App`](../../frontend/src/App.tsx) · [`RunSelectorSidebar`](../../frontend/src/components/RunSelectorSidebar.tsx)

Readable display helpers in [`displayLabels.ts`](../../frontend/src/components/displayLabels.ts) and [`segmentLabel.ts`](../../frontend/src/components/segmentLabel.ts) format track, player, reference, and segment labels (`You` for `local_player`, `Reference line N`, `Segment N · ...`, and `Trackmania map` when unnamed) across selectors and cards while keeping raw identifiers accessible in **Capture details**, tooltips, search, and API payloads.

[`OverlayPreviewPanel`](../../frontend/src/components/OverlayPreviewPanel.tsx) (**Recorded HUD preview**) pairs map-scoped focus-cue pinning (**Pin to HUD** / **Unpin** or `Auto · newest proposed / testing`) and compiled cues with the dark **Simulated Openplanet HUD** widget (`Pace Δt`, speed delta and speed in `km/h`, **Line offset from reference** bar, active cue or verdict flash banner, and frame scrub/jump controls).

**Practice** ([`PracticeWorkspace`](../../frontend/src/components/PracticeWorkspace.tsx) · [`PracticeTimingSheet`](../../frontend/src/components/PracticeTimingSheet.tsx)) queries session membership and run inventory separately from track progression, listing chronological laps (`Lap 01`, capture time, finish time/`DNF`, progression eligibility status, and **Review** jump to Lap review) alongside session management, hypothesis cohorts, run curation, and deletion history.

TanStack Query manages API state. Watcher revision and ingest-count changes invalidate relevant data. The backend also watches SQLite's `data_version` when serving projections. Vite proxies development API calls to the backend. The FastAPI CORS allowlist currently contains the local Vite origins on port 5173. [Query hooks](../../frontend/src/api/queries.ts) · [Projection service](../../src/vektor/web/projections.py) · [Vite config](../../frontend/vite.config.ts)
