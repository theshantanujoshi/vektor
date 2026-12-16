# Troubleshoot captures, analysis and the workstation

## The recorder is connected but no lap appears

Check the game clock first. Start a timed Solo run and drive through the finish. Idle telemetry shows the connection is working. A successful capture produces a final `ds_*.jsonl` file in a subfolder for the map. The bridge may leave an interrupted write as `.jsonl.part`, and it discards short or aborted runs under normal MLFeed operation. [Data Sender bridge](../src/vektor/overlay/datasender.py)

The HUD shows **Ready** until a valid lap start and fresh race timing are available. MLFeed's `gameTime` and the engine's `raceStartTime` establish elapsed time; vehicle visibility and process uptime do not. If it stays ready after the countdown, check that **MLHook** and **MLFeed: Race Data** are enabled and Data Sender publishes the race sources. `--map-uid` supplies identity only, not a lap clock. The Windows HUD hides when Trackmania loses foreground focus and returns when you switch back; capture continues while the game sends telemetry.

- **The map is empty.** Enable **MLHook** and **MLFeed: Race Data** in Openplanet. Use `--map-uid <uid>` if you need to provide the map identifier explicitly.
- **The JSONL exists but the lap is missing.** Open **Capture watcher** and check that the parent directory is registered and enabled, the watcher has settled the file, and the receipt shows `ingested`. For a custom `--capture-dir`, register that directory or import the file manually.
- **The lap appears but no personal best is listed.** **Practice** shows saved runs and their eligibility. Only completed, valid, active player runs count. A respawn or inferred wall impact can invalidate a Trackmania finish. [Openplanet setup](openplanet_setup.md) · [Practice lifecycle](technical/practice-lifecycle.md)

## The watcher reports a blocked or failed receipt

| Status | What to check |
| --- | --- |
| `pending_settle` | Wait for a quiet interval. The default is 1.75 s. A partial JSONL tail can trigger retries. |
| `ignored` | Read the receipt reason. Well-formed captures with fewer than two samples can be classified as aborted. |
| `ignored` with `deleted_by_operator` | Inspect the tombstone. Use **Allow reimport** if you intend to import the run again. Ordinary retry skips this receipt. |
| `failed` | Check the path, format, and the reported parse error. Once corrected, retry from **Capture watcher**. |
| `WATCHER_EXTERNAL` | A standalone watcher owns the lock for that data directory. Control it from its terminal. The workstation still reads its receipts. |

[Capture format](telemetry_format.md) · [Deletion and recovery](operations/deletion-backup-and-recovery.md)

## A comparison or HUD brief is missing

`OVERLAY_CONTEXT_NOT_FOUND` indicates that the requested map, ruleset or comparability key could not be resolved. Check the map and ruleset on the capture. `NO_COMPARABLE_REFERENCES` indicates that the selected group needs a reference run. Import a matching reference with `--ref`, or mark an existing eligible capture as a reference in **Practice**. [Comparability fields](technical/ingestion-and-schema.md) · [CLI reference](operations/cli-reference.md)

The native Openplanet HUD can load a previously fetched brief from its map cache when the server is unavailable. If port 8420 is busy, launch `uv run vektor ui --port 8430` and set the native plugin's **Backend API URL** to `http://127.0.0.1:8430`. The Python Data Sender bridge reads the local library directly. [Openplanet setup](openplanet_setup.md)

## Different tracks look identical

Data Sender supplies a track UID without its display name. Vektor looks up names in the headers of local Trackmania replay, map and cache files, including a redirected Windows Documents folder. It reads at most 64 KiB from each candidate file and skips cloud placeholders. Existing UID-only recordings receive these names in the workstation without rewriting their source data. The lap library shows the track beside each recording. A track whose name cannot be recovered shows an **Unnamed track** label with a stable identification code. Captures and comparison groups continue to use the recorded UID. [Capture setup](openplanet_setup.md)

## The local coach is unavailable

Run `uv run vektor narrate check` to inspect endpoint reachability and model selection. Verify that the model server is running, that the configured model ID matches an installed model, and that the base URL includes the compatible API prefix such as `/v1`. The default allows loopback hosts. A remote endpoint requires opt-in. For `RUN_NOT_ANALYZED`, analyze the lap first. A `fallback` result supplies a deterministic explanation when the model response cannot be grounded. [Narrator configuration](operations/configuration-and-data-layout.md)

`ENDPOINT_OFFLINE` with Windows error 10061 means the configured server refused the connection. For a local Ollama installation, start `ollama serve`, check `ollama list`, then use **Retry** on the failed explanation. For a recording session with limited video memory, the server can be started with `CUDA_VISIBLE_DEVICES=-1` in its environment to run on CPU. Cold CPU generation can take tens of seconds. Generated and deterministic Coach explanations both use readable segment labels in the workstation.

## Trackmania crashes during capture

A game exit can end the telemetry stream before the finish is saved. If GPU memory is constrained, run the recorder with `--no-hud` and stop concurrent model generation while driving. A connected bridge and an empty capture list describe separate conditions. Check for a finalized capture after restarting the game. [Recorded runtime observations](M4_RUNTIME_ACCEPTANCE.md)

## The workstation or data directory is unavailable

- **`SPA_NOT_BUILT`.** Build the frontend from the repository root, then reload the workstation. [Setup commands](operations/setup-and-development.md)
- **Temp directory access denied or disk full.** Use fresh `VEKTOR_HOME` and pytest temp paths on a writable volume. [Test commands](operations/testing-and-acceptance.md)
- **`PRACTICE_STORE_UNREADY` or `PRACTICE_OUTBOX_CORRUPT`.** Check the data directory and preserve a backup before recovering the affected store. [Recovery runbook](operations/deletion-backup-and-recovery.md)
- **`RUN_PENDING_DELETION`, `RUN_EXCLUDED` or `REFERENCE_IN_USE`.** Review the run's curation or deletion status in **Practice**. The deletion runbook explains the recovery options and what force deletion does to cited evidence. [Recovery runbook](operations/deletion-backup-and-recovery.md)
