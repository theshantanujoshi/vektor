# CLI Reference

Complete command reference extracted from [`src/vektor/cli.py`](../../src/vektor/cli.py) on merged `main` (`41ec08b`).

Invoke via `uv run vektor ...` or the registered console script `.\.venv\Scripts\vektor.exe ...` (`[project.scripts]` `vektor = "vektor.cli:app"` in [`pyproject.toml`](../../pyproject.toml); `-m vektor` and `-m vektor.cli` have no runnable `__main__` entrypoint). All database-backed commands accept `--data-dir <path>` to override `VEKTOR_HOME` / `~/.vektor`.

> **Status Note:** Only the `10` top-level commands/groups below exist on `main`. Planned M4 subcommands (`vektor session ...`, `vektor run ...`, `vektor verify --staged`) are **Unimplemented** ([Slices 2–5 Roadmap](../m4/SLICES_2_TO_5_ROADMAP.md)).

---

## 1. Core Pipeline Commands

| Command | Usage & Arguments | Options & Defaults | Purpose |
| :--- | :--- | :--- | :--- |
| **`vektor demo`** | `vektor demo` | `--help` | Runs deterministic M1-A synthetic closed-loop demo in an isolated temporary directory |
| **`vektor ingest`** | `vektor ingest <path>` | `--game` (`trackmania_2020`), `--player-id` (`local_player`), `--ref` (`false`), `--map-uid`, `--ruleset`, `--patch`, `--run-id`, `--data-dir` | Parses JSONL/CSV/JSON, enforces Slice 1 tombstones & deletion fence, persists SQLite + NPZ |
| **`vektor analyze`** | `vektor analyze <run_id>` | `--ref <list[str]>` (repeatable), `--data-dir` | Aligns run against active non-deleting refs, computes bounded deficit/onset attributions and hypotheses |
| **`vektor verify`** | `vektor verify <hypothesis_id>` | `--runs <list[str]>` (required, repeatable), `--data-dir` | Runs deterministic `evaluate_hypothesis()` (`t95` + practical gain) via authenticated Slice 1 verdict grant |
| **`vektor history`** | `vektor history` | `--player-id` (`local_player`), `--comparability-key`, `--data-dir` | Summarizes local runs and recurring segment weaknesses |
| **`vektor fetch-tmx`** | `vektor fetch-tmx <track_id>` | `--replay-id <int>`, `--out-dir <path>`, `--data-dir` | Fetches TMX metadata / optional replay under non-ML `PublicSourcePolicy` |

---

## 2. Daemon & Server Commands

### `vektor watch`
Runs standalone `TelemetryWatcherService` under `<data-dir>/watcher.lock`:
- `--watch-dir <list[Path]>` (repeatable; otherwise uses default Openplanet `runs/` + configured DB sources)
- `--role <str>` (`auto` | `player` | `reference`, default `auto`)
- `--auto-analyze` / `--no-auto-analyze` (default `--no-auto-analyze`; skips pending-deletion reference runs in Slice 1)
- `--scan-existing` / `--new-only` (default `--scan-existing`)
- `--recursive` / `--no-recursive` (default `--recursive`)
- `--once` (run single reconciliation + settle pass and exit)
- `--settle-seconds <float>` (default `1.75`)
- `--data-dir <path>`

### `vektor ui`
Launches FastAPI dashboard + SPA (`src/vektor/web/server.py`):
- `--host <str>` (default `127.0.0.1`)
- `--port <int>` (default `8420`)
- `--data-dir <path>`
- `--open` / `--no-open` (default `--open`)
- `--reload` (development auto-reload; note reload factory mode uses `VEKTOR_HOME` / `~/.vektor` directly)
- `--watch` / `--no-watch` (default `--watch`)
- `--scan-existing` / `--new-only` (default `--scan-existing`)

---

## 3. Overlay Subgroup (`vektor overlay`)

| Subcommand | Arguments & Options | Behavior |
| :--- | :--- | :--- |
| **`vektor overlay brief`** | `--map-uid <str>` (req), `--ruleset` (`standard_no_tas`), `--comparability-key`, `--hypothesis-id`, `--json`, `--data-dir` | Compiles read-only `OverlayBrief` (max 3 cues) |
| **`vektor overlay preview`** | `--run-id <str>` (req), `--hypothesis-id`, `--json`, `--data-dir` | Replays stored run offline through `OverlayStateMachine` |
| **`vektor overlay live`** | `--host` (`127.0.0.1`), `--port` (`28765`), `--map-uid`, `--ruleset` (`standard_no_tas`), `--capture`/`--no-capture` (`capture`), `--capture-dir`, `--hud`/`--no-hud` (`hud`), `--duration <float>`, `--data-dir` | Connects to Openplanet `Data Sender` TCP stream, runs live HUD, writes atomic `ds_*.jsonl` captures |

---

## 4. M3 LLM Narrator Subgroup (`vektor narrate`)

Shared LLM overrides on `run`, `hypothesis`, and `check`: `--model <str>`, `--base-url <str>`, `--allow-remote`/`--loopback-only`, `--data-dir <path>`.

| Subcommand | Arguments & Extra Options | Lock & Async Behavior |
| :--- | :--- | :--- |
| **`vektor narrate run`** | `<run_id>`, `--timeout <float>`, `--force`, `--wait`/`--no-wait` (`--wait`), `--json` | Acquires `narrator.lock` temporarily if UI worker absent (`M3-CLI-01`); `--no-wait` enqueues `queued` row only |
| **`vektor narrate hypothesis`** | `<hypothesis_id>`, `--timeout <float>`, `--force`, `--wait`/`--no-wait` (`--wait`), `--json` | Same `M3-CLI-01` lock rule; never overrides deterministic verdict |
| **`vektor narrate status`** | `[narration_id]`, `--json`, `--data-dir` | Shows specific narration record or recent jobs + `narrator.lock` holder |
| **`vektor narrate check`** | `--json`, `--data-dir` + shared overrides | Probes `/v1/models` on configured endpoint & reports `EndpointProbeStatus` + privacy guard |
