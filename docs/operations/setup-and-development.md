# Installation & Development Setup

Operational guide for installing dependencies, building the React workstation UI, and running local development services.

---

## 1. Prerequisites

| Requirement | Version / Constraint | Notes |
| :--- | :--- | :--- |
| **Python** | `>=3.12,<3.13` (`pyproject.toml`) | Required for backend package and dev tools (`ruff`, `pytest`, `pytest-cov`) |
| **`uv`** | Current release | Manages `.venv` from [`uv.lock`](../../uv.lock) and [`pyproject.toml`](../../pyproject.toml) |
| **Node.js & npm** | Modern LTS (e.g. Node 20/22+) | Needed only for building/developing [`frontend/`](../../frontend) |
| **Trackmania (2020) + Openplanet Next** *(optional)* | Windows | Required for live 60 Hz capture or in-game HUD; see [Openplanet Setup](../openplanet_setup.md) |
| **Local OpenAI-compatible LLM** *(optional)* | e.g. Ollama on `127.0.0.1:11434/v1` | Required only for M3 `vektor narrate` / UI Explain buttons |

---

## 2. Backend Environment Installation

From `<repo-root>`:

```powershell
uv sync --dev
```

Verify the environment without writing to your personal `~/.vektor` data directory:

```powershell
uv run ruff check src tests
$env:VEKTOR_HOME = "<writable-scratch-dir>\vektor_demo"
uv run vektor demo
```

---

## 3. Frontend UI Installation & Dev Workflow

The React 19 + TypeScript 5.8 + Tailwind 4 UI resides in [`frontend/`](../../frontend) (`package.json` `vektor-ui v0.2.0`):

```powershell
npm --prefix frontend install
npm --prefix frontend run typecheck
npm --prefix frontend test -- --run
npm --prefix frontend run build
```

`npm --prefix frontend run build` outputs the static production bundle into `src/vektor/web/static/`, which is ignored by Git and served directly by `vektor ui` at `http://127.0.0.1:8420`.

### Concurrent Frontend Hot-Reload Mode
1. Terminal 1 — Start backend API + daemons:
   ```powershell
   uv run vektor ui --no-open
   ```
2. Terminal 2 — Start Vite dev server (`vite.config.ts` proxies `/api/*` to `http://127.0.0.1:8420`):
   ```powershell
   npm --prefix frontend run dev
   ```
3. Open `http://127.0.0.1:5173`. CORS in [`src/vektor/web/app.py`](../../src/vektor/web/app.py) explicitly restricts cross-origin dev access to `http://127.0.0.1:5173` and `http://localhost:5173`.

---

## 4. Standard Local Workflows

- **Web Dashboard + Embedded Watcher + Narrator Worker:** `uv run vektor ui` (acquires `watcher.lock` unless standalone `vektor watch` is already running).
- **Standalone Headless Watcher:** `uv run vektor watch [--watch-dir <path>] [--auto-analyze]` (`vektor ui` detects `watcher.lock` and attaches cleanly in `external` observer mode).
- **Live Trackmania Bridge (`$0` Starter Access):** `uv run vektor overlay live` (connects to Openplanet `Data Sender` on `127.0.0.1:28765`, draws topmost HUD over Borderless Trackmania, writes `ds_*.jsonl` captures).
- **Sample Capture Fixture:** [`examples/sample_openplanet_capture.jsonl`](../../examples/sample_openplanet_capture.jsonl) can be tested safely under a scratch `VEKTOR_HOME` using `uv run vektor ingest examples/sample_openplanet_capture.jsonl`.
