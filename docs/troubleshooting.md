# Troubleshooting Guide

## Windows Temp Directory Permissions (`pytest` `WinError 5`)

If `pytest` raises `[WinError 5] Access is denied` under `%LOCALAPPDATA%\Temp`, route `TEMP` and `TMP` to a writable directory before running tests:

```powershell
$env:TEMP = "D:\tmp"
$env:TMP = "D:\tmp"
if (-not (Test-Path "D:\tmp")) { New-Item -ItemType Directory -Path "D:\tmp" | Out-Null }
.\.venv\Scripts\pytest.exe -v
```

## Watcher Lock & `409 WATCHER_EXTERNAL`

Only one process owns `~/.vektor/watcher.lock` at a time:

- If standalone `vektor watch` is already running, `vektor ui` launches cleanly in **`external` observer mode**.
- In external mode, pause/resume/rescan requests in the web UI return `409 WATCHER_EXTERNAL` by design; control or stop the standalone `vektor watch` terminal process instead.
- External ingests still refresh the UI automatically via `ProjectionService`'s read-only SQLite `PRAGMA data_version` check.

## Watcher Receipts (`ignored` vs `failed`)

- **`ignored`:** Syntactically valid file with `< 2` telemetry samples (for example, an aborted run during countdown). Left untouched on disk.
- **`failed`:** Truncated/corrupt JSONL line, missing position vectors, or unreadable capture. Original source files remain untouched; retry via the dashboard **Watcher Manager** panel (`POST /api/watcher/receipts/retry`).

## Port `8420` Already in Use

Openplanet's `S_OverlayApiUrl` defaults to `http://127.0.0.1:8420`. If another local process occupies port `8420`:

1. Start `vektor ui` on another port, e.g. `uv run vektor ui --port 8430`.
2. Update **Settings → Overlay HUD → Backend API URL** inside Openplanet (`F3`) to match `http://127.0.0.1:8430`.

## Overlay Brief Errors (`404` / `409`) & Offline Mode

- **`404 OVERLAY_CONTEXT_NOT_FOUND`:** No runs recorded yet for `(map_uid, ruleset)`. Drive one run or seed/ingest telemetry first.
- **`409 NO_COMPARABLE_REFERENCES`:** Player runs exist, but no `is_reference=True` run matches `(map_uid, ruleset)` yet. Record a spectated ghost (`is_spectated_ghost: true`) or upload/mark a reference run.
- **Backend stopped while driving:** If `vektor ui` is not running, Openplanet falls back to `PluginStorage\vektor\briefs\<map_uid>.json` (`cache`) if previously fetched on that map.
