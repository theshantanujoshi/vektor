# Vektor

Vektor is a local Trackmania (2020) workstation for reviewing laps and testing changes to your driving. It aligns a player lap with comparable reference runs, estimates where a time loss began, and suggests a drill for the affected segment. On later attempts it checks whether you executed the drill and whether the gain exceeded your baseline variation. You can capture and review laps without a reference. A reference is needed for comparative analysis.

## Try it with sample laps

From the repository root, with Python 3.12 and [uv](https://docs.astral.sh/uv/) installed, run the terminal demo.

```powershell
uv sync --locked --dev
uv run vektor demo
```

The demo creates a temporary database and prints an attribution report followed by a verification table. Expect a `SUPPORTED` verdict for the synthetic corner drill. To explore sample laps in the browser, build the frontend with Node.js and npm, then start the workstation. This PowerShell example uses a fresh local library.

```powershell
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
$env:VEKTOR_HOME = Join-Path ([System.IO.Path]::GetTempPath()) ("vektor-sample-" + [guid]::NewGuid())
uv run vektor ui --no-watch
```

Open `http://127.0.0.1:8420`, choose **Try sample runs**, and open a player lap. **Lap review** shows the finish time and matched comparison line above the track map. Select a segment on the map to highlight it in the telemetry below. Choose **Analyze against references** in **Attributions** to rank the sources of time loss. When a finding is available, **Review segment** in the lap summary opens its attribution. The sample library persists at `$env:VEKTOR_HOME` after the server stops. [Setup and development](docs/operations/setup-and-development.md)

## Use your own runs

| To do this | Start here |
| --- | --- |
| Import telemetry | Choose **Import a capture** or run `uv run vektor ingest examples/sample_openplanet_capture.jsonl` to try the included file. Use `--ref` when importing a reference. [Capture formats](docs/telemetry_format.md) |
| Capture a live finish on Windows | Start `uv run vektor ui` with its watcher enabled and run `uv run vektor overlay live` in a second terminal with Openplanet Data Sender active. [Openplanet setup](docs/openplanet_setup.md) |
| Explain a time loss | Open a player lap with at least one reference from the same game, category, ruleset, map, patch and timing method. Review the ranked factors, alternatives and estimated loss in milliseconds. [Analysis and verification](docs/technical/pipeline-and-verification.md) |
| Test a change over several attempts | Open a **Practice** session for the player and comparability group. Stage follow-up laps for a hypothesis and verify the cohort. The timing sheet shows captured laps. Personal-best progression uses eligible finishes. [Practice lifecycle](docs/technical/practice-lifecycle.md) |
| Manage the library | Exclude a lap to keep its data while omitting it from practice progression and future pipeline analysis. Deleting it removes stored data and records a tombstone that blocks reimport. [Deletion and recovery](docs/operations/deletion-backup-and-recovery.md) |

## Data and scope

Runs and derived results live under `VEKTOR_HOME`, which defaults to `~/.vektor`. The optional narrator sends a structured summary to an OpenAI-compatible endpoint when you request an explanation. The default is loopback. A remote endpoint requires explicit configuration. Analysis and hypothesis verification work without a model. [Configuration and data layout](docs/operations/configuration-and-data-layout.md)

The implemented adapter covers Trackmania single-player time trials. It reads sampled telemetry, including Openplanet JSONL and TMDojo CSV/JSON. A binary `.Replay.Gbx` provides header metadata only. Public exchange clients record benchmark-use policy, and the TAS ruleset has its own comparison group. [Ingestion and schema](docs/technical/ingestion-and-schema.md)

[Documentation index](docs/README.md) · [CLI reference](docs/operations/cli-reference.md) · [Architecture](ARCHITECTURE.md) · [Recorded M4 acceptance](docs/M4_RUNTIME_ACCEPTANCE.md)
