# CLI Reference

Run these commands from the repository root with `uv run vektor`. Append `--help` to inspect a command on your installed version.

Database-backed commands accept `--data-dir <path>` to override `VEKTOR_HOME` or the default `~/.vektor`. On Windows, you can also invoke the installed entry point at `.\.venv\Scripts\vektor.exe`. [CLI entry point](../../pyproject.toml)

---

## 1. Core Pipeline Commands

| Command | Usage & Arguments | Options & Defaults | Purpose |
| :--- | :--- | :--- | :--- |
| **`vektor demo`** | `vektor demo` | `--help` | Runs deterministic M1-A synthetic closed-loop demo in an isolated temporary directory |
| **`vektor ingest`** | `vektor ingest <path>` | `--game` (`trackmania_2020`), `--player-id` (`local_player`), `--ref` (`false`), `--map-uid`, `--ruleset`, `--patch`, `--run-id`, `--data-dir` | Parses JSONL/CSV/JSON, enforces Slice 1 tombstones & deletion fence, persists SQLite + NPZ |
| **`vektor analyze`** | `vektor analyze <run_id>` | `--ref <list[str]>` (repeatable), `--data-dir` | Aligns run against active non-deleting refs, computes bounded deficit/onset attributions and hypotheses |
| **`vektor verify`** | `vektor verify <hypothesis_id>` | Repeatable `--runs <run_id>` or `--staged` with optional `--only-session <session_id>`, plus `--data-dir` | Evaluates explicit follow-ups or the current practice cohort through the deterministic verdict pipeline |
| **`vektor history`** | `vektor history` | `--player-id` (`local_player`), `--comparability-key`, `--data-dir` | Lists stored runs and, with a comparability key, recurring attributions. Use progression for practice eligibility |
| **`vektor fetch-tmx`** | `vektor fetch-tmx <track_id>` | `--replay-id <int>`, `--out-dir <path>`, `--data-dir` | Fetches TMX metadata / optional replay under non-ML `PublicSourcePolicy` |

---

## 2. Daemon & Server Commands

### `vektor watch`
Runs standalone `TelemetryWatcherService` under `<data-dir>/watcher.lock`:
- `--watch-dir <list[Path]>` (repeatable; otherwise uses default Openplanet `runs/` + configured DB sources)
- `--role <str>` (`auto` | `player` | `reference`, default `auto`)
- `--auto-analyze` / `--no-auto-analyze` (default `--no-auto-analyze`; uses eligible reference runs)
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
- `--reload` (development auto-reload; the reload factory uses `VEKTOR_HOME` or `~/.vektor` and the app defaults for watcher startup)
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

## 4. Optional narrator (`vektor narrate`)

Shared LLM overrides on `run`, `hypothesis`, and `check`: `--model <str>`, `--base-url <str>`, `--allow-remote`/`--loopback-only`, `--data-dir <path>`.

| Subcommand | Arguments & Extra Options | Lock & Async Behavior |
| :--- | :--- | :--- |
| **`vektor narrate run`** | `<run_id>`, `--timeout <float>`, `--force`, `--wait`/`--no-wait` (`--wait`), `--json` | Acquires `narrator.lock` temporarily if UI worker absent (`M3-CLI-01`); `--no-wait` enqueues `queued` row only |
| **`vektor narrate hypothesis`** | `<hypothesis_id>`, `--timeout <float>`, `--force`, `--wait`/`--no-wait` (`--wait`), `--json` | Same `M3-CLI-01` lock rule; never overrides deterministic verdict |
| **`vektor narrate status`** | `[narration_id]`, `--json`, `--data-dir` | Shows specific narration record or recent jobs + `narrator.lock` holder |
| **`vektor narrate check`** | `--json`, `--data-dir` + shared overrides | Probes `/v1/models` on configured endpoint & reports `EndpointProbeStatus` + privacy guard |

## Practice commands

Use `vektor history` or the import output to find a comparability key. Practice commands emit JSON. The command-specific `--help` lists available options.

| Command | Behavior |
| --- | --- |
| `vektor session start --comparability-key <key>` | Start a session for `--player-id` (default `local_player`). Use `--title`, `--notes` or `--focus <hypothesis_id>` as needed. The default closes the current open session in that scope. |
| `vektor session list` | Filter by `--player-id`, `--comparability-key` or `--status` with the value `open` or `closed`. |
| `vektor session rename <session_id> <title>` and `vektor session close <session_id>` | Rename or close a session. |
| `vektor session assign <session_id> <run_id>` | Assign a run from the same player and comparison group. |
| `vektor session split <session_id> --runs <run_id> --title <title>` | Move selected runs to a new session. Repeat `--runs` to select more. |
| `vektor session backfill --comparability-key <key>` | Group eligible unassigned runs in an imported session. |
| `vektor progression --comparability-key <key>` | Return eligible times, personal bests and session membership for the selected player. |
| `vektor run exclude <run_id>` and `vektor run restore <run_id>` | Change practice eligibility while retaining the run. |
| `vektor run reference <run_id>` | Mark a run as reference. Pass `--no-reference` to change it back. |
| `vektor run delete <run_id> --yes` | Stage permanent deletion. `--delete-source-file` requests registered-capture cleanup, and `--force` permits cited evidence to be removed. |
| `vektor run cancel-delete <run_id>` | Attempt rollback while canonical data survives and the checkpoint permits cancellation. |
| `vektor run resolve-delete <run_id> --action <action> --reason "<reason>"` | Resolve ambiguous deletion. Choose `cancel` or `finalize` after inspecting the stored stage. |
| `vektor tombstone list` and `vektor tombstone restore <tombstone_id> --reason "<reason>"` | Inspect tombstones or permit future reingestion. Add `--requeue-watcher` for eligible receipts. |

### Hypothesis cohorts

After analysis has created a hypothesis, use the following commands with the IDs from your library.

| Subcommand under `vektor cohort` | Behavior |
| --- | --- |
| `show <hypothesis_id>` | Inspect the current checkpoint and verification state. |
| `start <hypothesis_id>` or `continue <hypothesis_id>` | Start or resume testing. `--session <session_id>` links a session. |
| `add-session <hypothesis_id> <session_id>` or `remove-session <hypothesis_id> <session_id>` | Change the cohort's session membership. |
| `focus <hypothesis_id>` | Set the practice focus with `--session <session_id>` and optional `--map-uid <uid>`. |
| `stage <hypothesis_id> <run_id>` or `exclude <hypothesis_id> <run_id>` | Include or exclude one run for this cohort. |
| `staged-runs <hypothesis_id>` | Inspect the candidate IDs for verification. |
| `reset <hypothesis_id> --yes` | Reset an eligible hypothesis and clear staged inputs. |
| `acknowledge <hypothesis_id>` | Acknowledge a recovered terminal verdict. Use `--note` to record a decision. |

Run `vektor verify <hypothesis_id> --staged` to evaluate the cohort. Use `--only-session <session_id>` to limit verification to one linked session. [Practice CLI implementation](../../src/vektor/practice/cli.py) · [Cohort rules](../technical/practice-lifecycle.md)
