# Test and verify Vektor

Run these commands from the repository root after installing the backend and frontend dependencies. [Setup](setup-and-development.md)

## Backend and frontend checks

Use a fresh data directory and pytest temp root. Choose a writable drive with enough space for the SQLite and observation fixtures.

```powershell
$vektorTestRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("vektor-test-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $vektorTestRoot | Out-Null
$env:VEKTOR_HOME = Join-Path $vektorTestRoot "home"
$vektorPytestRoot = Join-Path $vektorTestRoot "pytest"
.\.venv\Scripts\python.exe -m ruff check src tests
.\.venv\Scripts\python.exe -m pytest tests --basetemp $vektorPytestRoot
npm.cmd --prefix frontend test -- --run --pool=threads --maxWorkers=1
npm.cmd --prefix frontend run build
```

The build also runs TypeScript checking and regenerates the local bundle in `src/vektor/web/static/`. Use `npm.cmd --prefix frontend run typecheck` to check types by themselves. If the Windows temp directory is inaccessible, put `$vektorTestRoot` on a writable volume. [Troubleshooting](../troubleshooting.md)

## Try the complete workflow

Run `uv run vektor demo` for the deterministic synthetic analysis and verification loop. In a separate scratch library, run the workstation, load sample runs, analyze a lap, and select a segment. In **Practice**, start a session, assign a run, and check the progression table after excluding and restoring it. Use scratch captures for deletion checks. [README quickstart](../../README.md) · [Practice lifecycle](../technical/practice-lifecycle.md)

For live acceptance, finish two Trackmania attempts under the same map and ruleset. Check that both capture files produce ingest receipts, appear in the expected session, and have progression entries consistent with their eligibility. Use the recording bridge instructions for setup. [Openplanet setup](../openplanet_setup.md) · [Recorded acceptance and scope](../M4_RUNTIME_ACCEPTANCE.md)
