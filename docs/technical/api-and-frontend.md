# API & Frontend Architecture

Reference for Vektor's FastAPI server ([`src/vektor/web/`](../../src/vektor/web)) and React 19 local workstation frontend ([`frontend/`](../../frontend)).

---

## 1. FastAPI Application & Boundaries ([`src/vektor/web/app.py`](../../src/vektor/web/app.py))

- **Application Factory:** `create_app(...)` builds FastAPI (`version="0.4.0-m3"`) with interactive OpenAPI docs mounted at `/api/docs` and `/api/openapi.json`.
- **Upload Guard:** `POST /api/runs/ingest` enforces `_DEFAULT_MAX_UPLOAD_BYTES = 50 * 1024 * 1024` (`50 MiB`) -> `413 FILE_TOO_LARGE` and extension whitelist (`.jsonl`, `.ndjson`, `.csv`, `.json`) -> `415 UNSUPPORTED_FORMAT`.
- **CORS Policy:** Strictly restricted to local Vite dev origins (`http://127.0.0.1:5173`, `http://localhost:5173`), `allow_credentials=False`.
- **Lifespan Daemons:** On startup, optionally acquires `watcher.lock` (unless standalone `vektor watch` already holds it -> external observer mode) and starts `TelemetryWatcherService` (default `settle_seconds=1.75`) plus `NarratorWorkerService` (`narrator.lock`). Both stop cleanly on shutdown.
- **SPA & Unknown API Behavior:** All unknown `/api/{rest}` paths return structured JSON `404` (`ErrorEnvelope` with `code="NOT_FOUND"`); static assets from `src/vektor/web/static/` serve the built React SPA (returning `503 SPA_NOT_BUILT` if unbuilt).

---

## 2. HTTP API endpoints

Source: [`src/vektor/web/routes.py`](../../src/vektor/web/routes.py). Error responses use `ErrorEnvelope(error=ErrorDetail(code, message, details))`.

### Health, Runs, Analysis & History (`9` routes)
| Method & Path | Purpose | Key Error Codes |
| :--- | :--- | :--- |
| `GET /api/health` | Service status, version, store readiness | — |
| `GET /api/runs` | List `RunSummaryDTO` and `ComparabilityGroupDTO` | — |
| `POST /api/runs/ingest` | Multipart telemetry file ingest (`<= 50 MiB`) | `415 UNSUPPORTED_FORMAT`, `413 FILE_TOO_LARGE`, `400 UNSUPPORTED_GAME`, `400 INVALID_TELEMETRY` |
| `POST /api/runs/synthetic-seed` | Seed deterministic synthetic scenario runs | `400 UNKNOWN_SCENARIO` |
| `GET /api/runs/{run_id}` | Full `RunDetailDTO` (outcome, attributions, hypotheses) | `404 RUN_NOT_FOUND` |
| `POST /api/runs/{run_id}/analyze` | Align & attribute deficits (`AnalyzeRequestDTO`) | `404 RUN_NOT_FOUND`, `409 NO_COMPARABLE_REFERENCES`, `422 COMPARABILITY_MISMATCH`, `400 ANALYSIS_ERROR` |
| `GET /api/runs/{run_id}/projection` | Aligned charts & `TrackCorridorDTO` (`ProjectionService`) | `404 RUN_NOT_FOUND`, `404`, `422 COMPARABILITY_MISMATCH` |
| `GET /api/history/weaknesses` | Aggregated `WeaknessSummaryDTO` by factor/segment | — |
| `GET /api/public-sources` | Stored non-ML `PublicSourcePolicy` records | — |

### Hypotheses (`2` routes)
| Method & Path | Purpose | Key Error Codes |
| :--- | :--- | :--- |
| `GET /api/hypotheses` | List `HypothesisViewDTO` records | — |
| `POST /api/hypotheses/{hypothesis_id}/verify` | Deterministic follow-up evaluation (`VerifyRequestDTO`) | `404`, `404 RUN_NOT_FOUND`, `422 COMPARABILITY_MISMATCH` |

### Folder Watcher (`8` routes)
| Method & Path | Purpose | Key Error Codes |
| :--- | :--- | :--- |
| `GET /api/watcher/status` | Lock mode (`embedded` vs `external`), counts, sources, revision | — |
| `POST /api/watcher/sources` | Add `WatchSourceDTO` folder | `422 INVALID_WATCH_PATH` |
| `PATCH /api/watcher/sources/{source_id}` | Toggle `enabled`, `auto_analyze`, `role`, `recursive` | `404 WATCH_SOURCE_NOT_FOUND` |
| `DELETE /api/watcher/sources/{source_id}` | Remove watched folder registration | `404 WATCH_SOURCE_NOT_FOUND` |
| `POST /api/watcher/pause` | Pause embedded watcher sweep | `409 WATCHER_EXTERNAL` |
| `POST /api/watcher/resume` | Resume embedded watcher sweep | `409 WATCHER_EXTERNAL` |
| `POST /api/watcher/rescan` | Queue immediate rescan pass | `409 WATCHER_EXTERNAL` |
| `POST /api/watcher/receipts/retry` | Retry `failed` / `ignored` receipts (skips `deleted_by_operator`) | — |

### M2-C Overlay HUD (`4` routes)
| Method & Path | Purpose | Key Error Codes |
| :--- | :--- | :--- |
| `GET /api/overlay/brief` | Compile read-only `OverlayBrief` for `(map_uid, ruleset)` | `404 OVERLAY_CONTEXT_NOT_FOUND`, `409 NO_COMPARABLE_REFERENCES`, `422 OVERLAY_COMPARABILITY_MISMATCH` |
| `GET /api/overlay/prefs` | Fetch persisted `overlay_prefs.json` | — |
| `POST /api/overlay/pin` | Pin or clear active hypothesis cue for `map_uid` | `422 OVERLAY_PIN_INVALID`, `404 OVERLAY_CONTEXT_NOT_FOUND`, `404 HYPOTHESIS_NOT_FOUND` |
| `GET /api/overlay/preview/{run_id}` | Replay run offline through `OverlayStateMachine` (`OverlayPreviewDTO`) | `404 RUN_NOT_FOUND`, `404 OVERLAY_CONTEXT_NOT_FOUND`, `409 NO_COMPARABLE_REFERENCES`, `422 OVERLAY_COMPARABILITY_MISMATCH` |

### M3 Local LLM Narrator (`7` routes)
| Method & Path | Purpose | Key Error Codes |
| :--- | :--- | :--- |
| `GET /api/narrator/status` | Endpoint probe + effective `NarratorConfig` summary | `422 REMOTE_ENDPOINT_REJECTED` |
| `PATCH /api/narrator/config` | Persist updates to `narrator_prefs.json` | `422 NARRATOR_CONFIG_INVALID` |
| `POST /api/runs/{run_id}/narrate` | Enqueue `run_debrief` job (`202` async `NarrationRecord`) | `404 RUN_NOT_FOUND`, `409 RUN_NOT_ANALYZED`, `422 REMOTE_ENDPOINT_REJECTED` |
| `GET /api/runs/{run_id}/narrations` | List run debrief jobs | `404 RUN_NOT_FOUND` |
| `POST /api/hypotheses/{hypothesis_id}/narrate` | Enqueue `hypothesis_verify` job (`202` async `NarrationRecord`) | `404 HYPOTHESIS_NOT_FOUND`, `422 REMOTE_ENDPOINT_REJECTED` |
| `GET /api/hypotheses/{hypothesis_id}/narrations` | List hypothesis narration jobs | `404 HYPOTHESIS_NOT_FOUND` |
| `GET /api/narrations/{narration_id}` | Poll job status (`queued` -> `ready`/`fallback`/`unavailable`/`failed`) | `404 NARRATION_NOT_FOUND` |

The [practice router](../../src/vektor/web/practice_routes.py) adds session management at `/api/sessions`, curation and deletion under `/api/runs/{run_id}`, cohort staging under `/api/hypotheses/{hypothesis_id}`, and tombstone and progression routes. The Practice workspace uses these routes. A practice schema readiness error returns `503 PRACTICE_STORE_UNREADY`.

---

## 3. Frontend Architecture ([`frontend/`](../../frontend))

- **Stack (`vektor-ui v0.2.0`):** React `19.1.0`, TypeScript `5.8.3`, `@tanstack/react-query` `^5.74.0`, Tailwind CSS `^4.1.4`, Vite + Vitest (`jsdom`).
- **Workspace Layout ([`App.tsx`](../../frontend/src/App.tsx)):** Six sections (`overview`, `telemetry`, `attributions`, `hypotheses`, `practice`, `history`), keyboard search (`Ctrl/Cmd+K`), watcher revision invalidation polling (`runs`, `hypotheses`, `weaknesses` automatically refresh on watcher `revision` / `ingested` changes), and synchronized station scrub hook (`useSyncedProgress.ts`).
- **Component Inventory ([`frontend/src/components/`](../../frontend/src/components)):**
  - Navigation & Intake: `RunSelectorSidebar.tsx`, `RunIntakeBar.tsx`
  - Spatial & Telemetry Inspection: `TrackCorridorMap.tsx`, `SpatialTelemetryCharts.tsx`
  - Sessions, captured laps, progression and curation: `PracticeWorkspace.tsx` and the Practice components
  - Diagnosis & Coaching: `AttributionPanel.tsx`, `SegmentScorecardsPanel.tsx`, `HypothesisWorkbench.tsx`, `WeaknessHistoryPanel.tsx`
  - Operations & AI Debriefs: `WatcherManagerPanel.tsx`, `OverlayPreviewPanel.tsx`, `NarratorCard.tsx`, `NarratorConfigPanel.tsx`
- **Build Target:** `npm --prefix frontend run build` (`vite.config.ts`) outputs static bundle directly into `src/vektor/web/static/` (`vite` dev proxy forwards `/api` to `http://127.0.0.1:8420`).
