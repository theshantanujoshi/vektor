# Openplanet Setup Guide (Windows)

This guide covers installing **Openplanet Next** for Trackmania (2020) and linking [plugins/openplanet_vektor](../plugins/openplanet_vektor) so Vektor captures 60 Hz JSONL runs and renders the M2-C in-game HUD.

## 1. Install Trackmania (2020) & Openplanet Next

1. Install **Trackmania (2020)** (free Starter Access suffices for solo time trials and local ghost references) via Ubisoft Connect, Steam, or the Epic Games Store.
2. Ensure Trackmania is completely closed.
3. Download and run the Openplanet installer from [openplanet.dev/download](https://openplanet.dev/download), pointing it at your Trackmania installation folder.
4. Launch Trackmania once until you reach the main menu, then press **`F3`** to confirm the Openplanet overlay bar opens cleanly.
5. Verify **`VehicleState`** is present (it ships bundled with Openplanet Next and is declared in [info.toml](../plugins/openplanet_vektor/info.toml)).

## 2. Link the Vektor Plugin Folder

Create a Windows directory junction (recommended so updates to the repo immediately reflect in Openplanet) from PowerShell or Command Prompt:

```powershell
$pluginsDir = Join-Path $env:USERPROFILE "OpenplanetNext\Plugins"
New-Item -ItemType Directory -Force -Path $pluginsDir | Out-Null
cmd /c mklink /J "$pluginsDir\vektor" "D:\project\plugins\openplanet_vektor"
```

Alternatively, copy the contents of `plugins\openplanet_vektor\` (`info.toml`, `main.as`, `overlay.as`) into `%USERPROFILE%\OpenplanetNext\Plugins\vektor\`.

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

### Brief Fetching & Driving Lifecycle Guarantees

- **Zero per-frame HTTP during driving:** `OverlayStep60Hz` runs offline against memory/disk; network requests (`CoroFetchBrief`) run asynchronously outside active driving (`!g_isDrivingActive`) on map load, after a `2.5 s` post-finish cooldown, or via manual refresh.
- **Respawn / track reacquisition:** Deviations `> 25 m` (`respawnDeviationM`) trigger a full-track 3D Euclidean search to resynchronize arc length and reset incomplete segment cues cleanly.
- **No auto-verification:** Post-segment `[PASSED]` / `[MISSED]` / `[INFO]` flashes are strictly informational; verify follow-up hypotheses explicitly inside `vektor ui` (`vektor verify`).

