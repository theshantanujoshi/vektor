# Troubleshooting Guide

For destructive-operation safeguards, backup commands, and crash-recovery guarantees, see [Deletion, Backup, and Recovery](operations/deletion-backup-and-recovery.md).

## Windows Temp Directory Permissions (`WinError 5`) or System-Drive Exhaustion (`Errno 28` / `disk is full`)

If `pytest` raises `[WinError 5] Access is denied` under `%LOCALAPPDATA%\Temp`, fails through a `uv` `.exe` trampoline, or hits `OSError: [Errno 28] No space left on device` / `sqlite3.OperationalError: database or disk is full` on a constrained `C:` drive, isolate both `VEKTOR_HOME` and `--basetemp` onto a writable volume with headroom:

```powershell
$env:VEKTOR_HOME = "<writable-drive>\tmp\vektor_test_home"
New-Item -ItemType Directory -Force -Path $env:VEKTOR_HOME | Out-Null
.\.venv\Scripts\python.exe -m pytest tests -v --basetemp="<writable-drive>\tmp\pytest_tmp"
```

Never point tests at your real `~/.vektor` data directory. See [Testing and Acceptance Procedures](operations/testing-and-acceptance.md).

## Watcher Lock & `409 WATCHER_EXTERNAL`

Only one process owns `<VEKTOR_HOME>/watcher.lock` at a time:

- If standalone `vektor watch` is already running, `vektor ui` launches cleanly in **`external` observer mode**.
- In external mode, pause/resume/rescan requests in the web UI return `409 WATCHER_EXTERNAL` by design; control or stop the standalone `vektor watch` terminal process instead.
- External ingests still refresh the UI automatically via `ProjectionService`'s read-only SQLite `PRAGMA data_version` check.

## Watcher Receipts (`ignored`, `failed`, and `deleted_by_operator`)

- **`ignored`:** Syntactically valid file with `< 2` telemetry samples (for example, an aborted run during countdown). Left untouched on disk.
- **`ignored` (`last_error="deleted_by_operator"`):** Created/retained when a captured run was removed under an operator deletion tombstone. Both explicit and bulk `WatcherStore.reset_receipts_for_retry()` calls skip `deleted_by_operator` receipts automatically so retried failed files never resurrect deleted runs.
- **`failed`:** Truncated/corrupt JSONL line, missing position vectors, or unreadable capture. Original source files remain untouched; retry via the dashboard **Watcher Manager** panel (`POST /api/watcher/receipts/retry`).

## Port `8420` Already in Use

Openplanet's `S_OverlayApiUrl` defaults to `http://127.0.0.1:8420`. If another local process occupies port `8420`:

1. Start `vektor ui` on another port, e.g. `uv run vektor ui --port 8430`.
2. Update **Settings → Overlay HUD → Backend API URL** inside Openplanet (`F3`) to match `http://127.0.0.1:8430`.

## Overlay Brief Errors (`404` / `409`) & Offline Mode

- **`404 OVERLAY_CONTEXT_NOT_FOUND`:** No runs recorded yet for `(map_uid, ruleset)`. Drive one run or seed/ingest telemetry first.
- **`409 NO_COMPARABLE_REFERENCES`:** Player runs exist, but no active non-deleting `is_reference=True` run matches `(map_uid, ruleset)` yet. Record a spectated ghost (`is_spectated_ghost: true`) or mark/ingest a reference run.
- **Backend stopped while driving:** If `vektor ui` is not running, Openplanet falls back to `PluginStorage\vektor\briefs\<map_uid>.json` (`cache`) if previously fetched on that map.

## M3 Local LLM Narrator Errors

- **`REMOTE_ENDPOINT_REJECTED` (`422`):** `base_url` resolved to a non-loopback host while `allow_remote=False` (default). Point `VEKTOR_LLM_BASE_URL` at `http://127.0.0.1:11434/v1` (or pass `--allow-remote` intentionally).
- **`ENDPOINT_OFFLINE` / `MODEL_UNAVAILABLE` (`status="unavailable"`):** Ensure local Ollama (`127.0.0.1:11434/v1`) or your OpenAI-compatible server is running and the configured model tag is pulled. Verify with `uv run vektor narrate check`.
- **`status="fallback"` (`GROUNDING_REJECTED`):** Local model output failed numeric/verdict grounding verification after 1 bounded repair retry (e.g., `VEKTOR_LLM_MAX_OUTPUT_TOKENS` too tight or noisy model response). Deterministic coaching remains intact and retryable once model/config is corrected.
- **`409 RUN_NOT_ANALYZED`:** Only player runs with persisted attributions can be debriefed via `POST /api/runs/{run_id}/narrate` or `vektor narrate run`.

## M4 Slice 1 Practice Lifecycle & Storage Exceptions

- **`DeletedRunTombstoneError`:** Re-ingesting a globally deleted `run_id` or matching `(comparability_key, telemetry_sha256)` (or legacy raw-file SHA-256) is blocked fail-closed by `practice.db` (`deleted_tombstones`).
- **`TombstoneReadinessError`:** Raised if `practice.db` exists on disk without initialized required guard tables (`deleted_tombstones`, `pending_deletes`, `run_curations`). Inspect/recover `practice.db` rather than bypassing; silent skip is disabled by design.
- **`RunPendingDeletionError` / `RunExcludedError` / `RunLifecycleEligibilityError`:** Raised when an operation targets a run in `pending_deletes`/`deleting`, soft-excluded in `run_curations`, or altered mid-flight under `lifecycle_operation_lock`.
- **`ReferenceCitationError`:** Raised by `LocalRunStore.delete_run(run_id, force=False)` when a reference run is still cited by surviving attributions or external/unknown-ownership `track_snapshots`. Pass `force=True` only after reviewing cascade consequences in [Deletion, Backup, and Recovery](operations/deletion-backup-and-recovery.md).
- **`SPA_NOT_BUILT` (`503`):** Web UI static bundle (`src/vektor/web/static/index.html`) is not present. Run `npm --prefix frontend run build` or use the Vite dev server on `http://127.0.0.1:5173`.
