# Configuration and local data

The data directory holds the run library and related application state. Capture files can live outside it.

---

## Data directory resolution (`VEKTOR_HOME`)

Implemented by `default_data_dir()` in [`src/vektor/storage/store.py`](../../src/vektor/storage/store.py):

```text
CLI --data-dir (explicit arg)  >  VEKTOR_HOME (env var, tilde-expanded)  >  ~/.vektor (default)
```

- Always set `VEKTOR_HOME` to a scratch path (outside the repository and away from real user telemetry) when running tests or experiments.

### Local Data Directory Tree (`<VEKTOR_HOME>`)

```text
<VEKTOR_HOME>/
├── vektor.db                   # Runs metadata, attributions, hypotheses, snapshots, public_sources
├── observations/
│   └── <sanitized_run_id>.npz  # Compressed float/bool NumPy telemetry frame arrays
├── watcher.db                  # Watched folder registry & ingest_receipts
├── watcher.lock                # Single-owner process lock (standalone `watch` vs embedded `ui`)
├── narrator.db                 # Persisted LLM narration requests, outputs & grounding reports
├── narrator_prefs.json         # Narrator endpoint, model and generation settings
├── narrator.lock               # Single-owner worker lock (UI worker vs temporary CLI worker)
├── overlay_prefs.json          # HUD thresholds (120m/2.5s/25m/2m) & pinned_by_map focus cues
├── pin_generations.db          # Durable pin identity and interrupted preference writes
├── practice.db                 # Sessions, curation, cohorts, tombstones and recovery checkpoints
├── .practice_lifecycle.lock    # OS byte-0 lock for lifecycle mutations (never unlinked)
└── .practice_delete_exec.lock  # OS byte-0 lock for deletion staging (never unlinked)
```

*(WAL companion files `-wal` / `-shm` appear alongside active SQLite WAL databases.)*

---

## Environment variables

### Core Runtime & BLAS Safety
| Variable | Default / Effect | Source |
| :--- | :--- | :--- |
| **`VEKTOR_HOME`** | Unset (`~/.vektor` fallback) | [`store.py`](../../src/vektor/storage/store.py) |
| **`VEKTOR_CAPTURE_DIR`** | Unset (Openplanet `PluginStorage/vektor/runs` fallback). Overrides the DataSender recorder and automatic watcher root. An explicit `overlay live --capture-dir` takes precedence for that recorder. | [`watcher/db.py`](../../src/vektor/watcher/db.py) |
| **`OPENBLAS_NUM_THREADS`** | Defaults to `"1"` via `os.environ.setdefault(...)` if unset | [`__init__.py`](../../src/vektor/__init__.py) |

The BLAS default limits the number of worker threads used by NumPy and SciPy.

### Optional narrator

Resolution precedence (`resolve_narrator_config` in [`src/vektor/narrator/config.py`](../../src/vektor/narrator/config.py)):
**Pydantic defaults < `narrator_prefs.json` < `VEKTOR_LLM_*` environment variables < explicit CLI/API overrides**.

| Variable | Field | Default (`NarratorPrefs` / `NarratorConfig`) | Purpose |
| :--- | :--- | :--- | :--- |
| **`VEKTOR_LLM_BASE_URL`** | `base_url` | `http://127.0.0.1:11434/v1` | OpenAI-compatible local base URL |
| **`VEKTOR_LLM_MODEL`** | `model` | `None` (must be set/configured before generation) | Model ID (e.g. `qwen2.5:1.5b`) |
| **`VEKTOR_LLM_ALLOW_REMOTE`** | `allow_remote` | `false` (`bool`: `1/true/yes/on` vs `0/false/no/off`) | Must be explicitly true to allow non-loopback hosts |
| **`VEKTOR_LLM_TIMEOUT_S`** | `timeout_s` | `45.0` | HTTP request timeout in seconds |
| **`VEKTOR_LLM_MAX_CONTEXT_TOKENS`** | `max_context_tokens` | `3072` | Context token cap sent in request |
| **`VEKTOR_LLM_MAX_OUTPUT_TOKENS`** | `max_output_tokens` | `768` | Output token cap (tight caps trigger repair/fallback) |
| **`VEKTOR_LLM_TEMPERATURE`** | `temperature` | `0.2` | Sampling temperature |
| **`VEKTOR_LLM_API_KEY`** | `api_key` | `None` | Optional bearer token for compatible endpoints |

---

## Overlay preferences (`overlay_prefs.json`) Defaults

Defaults from [OverlayPrefs](../../src/vektor/overlay/prefs.py)
- `lookahead_m`: `120.0`
- `flash_duration_s`: `2.5`
- `respawn_deviation_m`: `25.0`
- `sample_step_m`: `2.0`
- `pinned_by_map`: `{}`

---

## Openplanet storage on Windows

Defined in [`src/vektor/watcher/db.py`](../../src/vektor/watcher/db.py) (`default_openplanet_runs_dir()`):

```text
%USERPROFILE%\OpenplanetNext\
├── Plugins\vektor\                            # Optional symlink/copy of plugins/openplanet_vektor/
└── PluginStorage\vektor\
    ├── runs\<map_uid>\<run_id>.jsonl          # Default watcher root directory (recursive)
    └── briefs\<map_uid>.json                  # Native plugin cache of the last successful brief
```
