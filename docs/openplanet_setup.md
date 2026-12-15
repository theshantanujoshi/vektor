# Record Trackmania laps on Windows

Install Trackmania (2020) and Openplanet Next, then use Data Sender to stream telemetry to Vektor. Build the workstation first if you plan to review laps in the browser. [Openplanet installer](https://openplanet.dev/download) · [Vektor setup](operations/setup-and-development.md)

## Record a lap with Data Sender

1. Close Trackmania before installing Openplanet. Launch the game afterward and press **F3** to open Openplanet.
2. In Openplanet's plugin manager, install **Data Sender**, **MLHook**, and **MLFeed: Race Data**. MLFeed supplies the map UID and race events. Use Data Sender's Regular mode.
3. In one terminal at the repository root, run:

   ```powershell
   uv run vektor ui
   ```

4. In a second terminal, run the recorder. Use the same `VEKTOR_HOME` in both terminals if you set it explicitly.

   ```powershell
   uv run vektor overlay live --no-hud
   ```

5. In Trackmania, choose **Play → Solo**, load a map and finish a timed run. Finish a second attempt on the same map to practice under the same comparison conditions. Vektor finalizes each completed capture as a `ds_*.jsonl` file. Once the watcher settles the file, look for its time in **Lap library** or **Practice**. The **Capture watcher** panel shows the ingest receipt.
6. To group future attempts automatically, open **Practice**, select the matching map/ruleset and player, and start a session. Use **Assign run** for any finishes captured before the session started. To compare driving lines, import or designate a comparable reference.

Data Sender defaults to `127.0.0.1:28765`. If map detection is unavailable, supply `--map-uid <uid>`. This sets map identity. Install MLFeed to supply its race signals. The default capture root is `%USERPROFILE%\OpenplanetNext\PluginStorage\vektor\runs`. If you use `--capture-dir`, register that folder in **Capture watcher** or pass it to the standalone watcher with `--watch-dir`. [CLI reference](operations/cli-reference.md) · [Capture troubleshooting](troubleshooting.md)

## Display live coaching cues

Run `uv run vektor overlay live` with Trackmania in **Borderless Windowed** mode to enable Vektor's compact dark click-through Windows HUD. The bridge compiles a brief from the local library, so keep the reference and player captures in the same data directory it uses; the compiler chooses references by role and prefers valid runs. Both the Windows HUD and the native Openplanet HUD present pace delta (`Pace vs reference`, while `vektor overlay live` can also display `Lap time` and `Recording lap` when no reference comparison is active), speed (`km/h`), lateral racing-line offset (`Line +/-X.X m`), active coaching cues with readable map and segment labels, and verdict flashes (`[PASSED]`, `[MISSED]`, `[INFO]`). Use **Recorded HUD preview** in the workstation to replay cues offline on a saved lap. Cue flashes are informational only; verify a hypothesis separately when follow-up runs are available. Live in-game HUD verification has not yet been re-run after the compact dark HUD label polish (the recorded Data Sender session captured telemetry with `--no-hud`). [How verification works](technical/pipeline-and-verification.md) · [M4 runtime acceptance](M4_RUNTIME_ACCEPTANCE.md)

## Load the native Openplanet plugin

The repository also includes a native AngelScript capture plugin and HUD. This path requires Openplanet Developer Signature Mode for unsigned local plugins. Copy the files in the plugin directory into `%USERPROFILE%\OpenplanetNext\Plugins\vektor\` and restart Trackmania. The Data Sender path uses installed signed plugins and works with Starter Access. [Native plugin files](../plugins/openplanet_vektor) · [Recorded Data Sender acceptance](M4_RUNTIME_ACCEPTANCE.md)

Under **F3 → Scripts**, use **vektor Telemetry Capture** and **vektor Coaching HUD**. The native HUD ([`overlay.as`](../plugins/openplanet_vektor/overlay.as)) fetches briefs from `http://127.0.0.1:8420` by default, caches successful responses by map under `PluginStorage\vektor\briefs\`, and formats map fallback (`Trackmania map`) and segment headings (`Segment N ...`) to match the workstation. Use **Refresh vektor Brief** outside active driving if a cue or reference changed. Under **F3 → Settings → Overlay HUD**, the plugin exposes **Enable Live Coaching HUD**, **Backend API URL**, **Auto-hide Outside Active Session**, **Show Lateral Line Bar**, and **HUD Background Alpha** (`0.25`–`1.0`, default `0.97`). [Wire format](telemetry_format.md)
