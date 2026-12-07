# Set up Vektor for local use and development

Install Python 3.12 and [uv](https://docs.astral.sh/uv/). To build the workstation, install Node.js and npm. The locked Vite release accepts Node.js 20.19 or later in the 20.x line, or 22.12 and later. The setup was verified with Node.js 24. Trackmania and Openplanet are needed for live capture on Windows. A local model server is optional. [Package configuration](../../pyproject.toml) · [Frontend dependencies](../../frontend/package.json)

## Install and run the workstation

From the repository root in PowerShell:

```powershell
uv sync --locked --dev
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
uv run vektor ui
```

Open `http://127.0.0.1:8420`. The build writes the React bundle to `src/vektor/web/static/`. For an isolated sample library or a terminal-only demo, follow the quickstart. [README quickstart](../../README.md)

## Run Vite against a local API

Use a new data directory for development. Run the API in one terminal.

```powershell
$env:VEKTOR_HOME = Join-Path ([System.IO.Path]::GetTempPath()) ("vektor-dev-" + [guid]::NewGuid())
uv run vektor ui --no-open --no-watch
```

In another terminal, run:

```powershell
npm.cmd --prefix frontend run dev
```

Open `http://127.0.0.1:5173`. Vite proxies `/api` to `127.0.0.1:8420`. Set `VEKTOR_HOME` before using the backend's `--reload` option because its reload factory reads the environment. [Vite config](../../frontend/vite.config.ts) · [Server entry point](../../src/vektor/web/server.py)

## Verify a change

Run the checks before sharing a change. Each backend test run uses a fresh data directory and its own pytest temp directory. [Testing and acceptance](testing-and-acceptance.md)

To record a finish, configure the Windows capture bridge. To use the same library from the CLI, give both commands the same `--data-dir` or environment value. [Openplanet setup](../openplanet_setup.md) · [CLI reference](cli-reference.md)
