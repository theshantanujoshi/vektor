# Openplanet Setup Guide (Windows)

This guide covers installing **Openplanet Next** for Trackmania (2020) and linking [plugins/openplanet_vektor](../plugins/openplanet_vektor) so Vektor captures 60 Hz JSONL runs and renders the M2-C in-game HUD.

## 1. Install Trackmania (2020) & Openplanet Next

1. Install **Trackmania (2020)** (**Starter Access** works free with signed Openplanet Plugin Manager plugins such as **Data Sender**; **Club Access** is required by Openplanet only if switching Signature Mode to **Developer** to load unsigned local [plugins/openplanet_vektor](../plugins/openplanet_vektor)).
2. Ensure Trackmania is completely closed.
3. Download and run the Openplanet installer from [openplanet.dev/download](https://openplanet.dev/download), pointing it at your Trackmania installation folder (`Trackmania.exe`).
4. Launch Trackmania once until you reach the main menu, then press **`F3`** to confirm the Openplanet overlay bar opens cleanly.
5. **Recommended $0 Starter Access Bridge (`Data Sender`):**
   - Inside `F3 → PlugIn Manager`, install **`Data Sender`** (and optional **`MLHook`** + **`MLFeed: Race Data`** for automatic `map_uid`, countdown, and finish events).
   - Switch Trackmania Display Mode to **Borderless Windowed**, then run `uv run vektor overlay live` alongside `uv run vektor ui` to drive `OverlayStateMachine` live and capture 60 Hz JSONL runs automatically with zero Club Access fee.

## 2. Link the Vektor Plugin Folder

Create a Windows directory junction from the repository root (so updates to the repo immediately reflect in Openplanet) using PowerShell or Command Prompt:

```powershell
$repoRoot = (Get-Location).Path
$pluginsDir = Join-Path $env:USERPROFILE "OpenplanetNext\Plugins"
New-Item -ItemType Directory -Force -Path $pluginsDir | Out-Null
cmd /c mklink /J "$pluginsDir\vektor" (Join-Path $repoRoot "plugins\openplanet_vektor")
```

Alternatively, copy the contents of [plugins/openplanet_vektor](../plugins/openplanet_vektor) (`info.toml`, `main.as`, `overlay.as`) into `%USERPROFILE%\OpenplanetNext\Plugins\vektor\`.

> **Starter Access vs. Unsigned Plugin:** With Starter Access + **Data Sender**, `uv run vektor overlay live` connects to `127.0.0.1:28765`, renders a topmost transparent HUD over Borderless Windowed Trackmania, and writes atomic `.jsonl.part` -> `ds_<map_uid>_<epoch>_<ms>.jsonl` captures cleanly into `%USERPROFILE%\OpenplanetNext\PluginStorage\vektor\runs\<map_uid>\` (unless overridden via `--capture-dir`). Linking `plugins\openplanet_vektor` directly is required only for the native AngelScript `main.as`/`overlay.as` plugin under Openplanet Signature Mode.

## 3. Local Openplanet Storage Paths

Inside Trackmania, Openplanet isolates Vektor plugin data under `%USERPROFILE%\OpenplanetNext\PluginStorage\vektor\`:

- **60 Hz JSONL captures:** `runs\<map_uid>\<run_id>.jsonl` (watched automatically by `vektor watch` and `vektor ui`).
- **Offline M2-C brief cache:** `briefs\<map_uid>.json` (populated after successful HTTP fetches from `vektor ui` and used when the dashboard server is stopped).

## 4. Using the `F3` Overlay Workflow In-Game

Once Trackmania is running and a track is loaded:

1. Press **`F3`** to toggle the Openplanet overlay bar.
2. Open **Scripts** and confirm both menu items are present:
   - **`vektor Telemetry Capture`** (`S_Enabled`): toggles 60 Hz JSONL capture (`runs\<map_uid>\<run_id>.jsonl`).
   - **`vektor Coaching HUD`** (`S_OverlayEnabled`): toggles the live M2-C overlay window (`vektor Coaching HUD`).
   - **`Refresh vektor Brief`** (visible outside active driving): forces an off-loop refresh from `S_OverlayApiUrl` (`http://127.0.0.1:8420`).
3. Optional Openplanet settings (`F3` → **Settings**):
   - **`Capture` → `Show Capture Status Window`** (`S_ShowHud`): shows active map UID, live/spectated-ghost mode, and sample count.
   - **`Overlay HUD`:** configures `Backend API URL` (`S_OverlayApiUrl`), `Auto-hide Outside Active Session` (`S_OverlayAutoHide`), `Show Lateral Line Bar` (`S_OverlayShowLineBar`), and `HUD Background Alpha` (`S_OverlayAlpha`).

### Brief Fetching, Watcher Readiness & Driving Lifecycle Guarantees

- **Zero per-frame HTTP during driving:** `OverlayStep60Hz` runs offline against memory/disk; network requests (`CoroFetchBrief`) run asynchronously outside active driving (`!g_isDrivingActive`) on map load, after a `2.5 s` post-finish cooldown, or via manual refresh.
- **Respawn / track reacquisition:** Deviations `> 25 m` (`respawn_deviation_m`) trigger a full-track 3D Euclidean search to resynchronize arc length and reset incomplete segment cues cleanly.
- **No auto-verification:** Post-segment `[PASSED]` / `[MISSED]` / `[INFO]` flashes are strictly informational; verify follow-up hypotheses explicitly inside `vektor ui` or via `vektor verify`.
- **Watcher ingestion & receipts:** `vektor ui` (embedded watcher) and standalone `vektor watch` debounce settled writes (`1.75 s` default quiet window) in `watcher.db`. See [Telemetry & Overlay Brief Formats](telemetry_format.md), [Storage & Consistency](technical/storage-and-consistency.md), and [Troubleshooting](troubleshooting.md).

