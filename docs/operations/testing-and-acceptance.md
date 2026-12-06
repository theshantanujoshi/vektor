# Testing & Acceptance Procedures

Verification commands and isolation rules required on Vektor `main` (`41ec08b`).

---

## 1. Mandatory Isolation Rules (Windows & Multi-Drive Workstations)

1. **Protect Real User Telemetry:** Never run automated tests, experimental demos, or CLI integration scripts against your real `~/.vektor` directory. Set `VEKTOR_HOME` to a fresh temporary folder before invoking any command that initializes `LocalRunStore`.
2. **Isolate `--basetemp` Away from Constrained Drives & `.exe` Trampolines:** On Windows systems where `%LOCALAPPDATA%\Temp` hits permission errors (`WinError 5`), `uv` `.exe` script shims misbehave, or `C:` has limited free headroom (`Errno 28` / `sqlite3.OperationalError: database or disk is full`), invoke Python directly inside `.venv` and place `--basetemp` and `VEKTOR_HOME` on a writable drive with ample free space:

```powershell
$vektorHome = "<writable-drive>\tmp\vektor_test_home"
$pytestTmp  = "<writable-drive>\tmp\vektor_basetemp"
New-Item -ItemType Directory -Force -Path $vektorHome | Out-Null
$env:VEKTOR_HOME = $vektorHome

# Confirm isolation resolves cleanly BEFORE running pytest
.\.venv\Scripts\python.exe -B -c "import pathlib; from vektor.storage.store import default_data_dir; assert default_data_dir().resolve() == pathlib.Path(r'$vektorHome').resolve()"

# Run complete backend test suite
.\.venv\Scripts\python.exe -m pytest tests -v --basetemp="$pytestTmp"
```

Expected current baseline on `41ec08b` (`26` Python test files): **`102 passed, 0 failed, 0 errors, 0 skipped`** (plus 1 upstream Starlette `httpx` deprecation warning).

---

## 2. Code Quality & Frontend Checks

```powershell
# Python linter (Ruff: E, F, I, UP, B, SIM; line-length 100)
.\.venv\Scripts\python.exe -m ruff check src tests

# Frontend typecheck, unit tests & production bundle (7 Vitest test files)
npm --prefix frontend run typecheck
npm --prefix frontend test -- --run
npm --prefix frontend run build
```

*(Note: `npm --prefix frontend run build` regenerates gitignored bundle files inside `src/vektor/web/static/`.)*

---

## 3. Continuous Frozen-Path & Overlay Diff Gates

Any documentation-only or future M4 Slice work must verify zero unintended changes to frozen M1–M3 and M2-C/UI paths:

```powershell
# M1–M3 analytical, narrator, watcher locking/readiness, Openplanet plugin & dependency lockfiles
git diff --exit-code m3-complete -- src/vektor/core/ src/vektor/alignment/ src/vektor/attribution/ src/vektor/hypothesis/ src/vektor/coaching/ src/vektor/adapters/ src/vektor/narrator/ plugins/openplanet_vektor/ src/vektor/watcher/locking.py src/vektor/watcher/readiness.py pyproject.toml uv.lock

# Overlay HUD preservation against pre-M4 visual baseline 0ada3b7
git diff --exit-code 0ada3b7 -- src/vektor/overlay/
```

Both commands must exit `0` with empty diff output.

---

## 4. Synthetic Smoke & Docs Sanity Checks

```powershell
# Deterministic synthetic end-to-end verification (does not touch ~/.vektor)
.\.venv\Scripts\vektor.exe demo
```
