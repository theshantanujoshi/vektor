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
