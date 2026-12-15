# vektor M3 Live Local Runtime Acceptance Checklist

> **Historical November 2026 Checkpoint:** This checklist records the M3 release-gate verification (`m3-complete`, `448d2a3`). For current workstation documentation and later acceptance evidence, see [the documentation index](README.md) and [M4 runtime acceptance](M4_RUNTIME_ACCEPTANCE.md).

M3 was accepted after live runtime verification. The release tag is `m3-complete`.

**Baseline Frozen Tag:** `m2-c-complete` (`9eaf214`)  
**Release Hardware & Runtime:** `NVIDIA GeForce RTX 3050 Laptop GPU` (`4,096 MiB` VRAM), `15.34 GiB` RAM, Windows 11, Ollama `0.40.19` (`D:\Ollama`), model `qwen2.5:1.5b` (`65ec06548149`, `986 MB` `Q4_K_M`, Apache 2.0, `OLLAMA_MODELS=D:\ollama-models`, `OLLAMA_CONTEXT_LENGTH=4096`, `OLLAMA_HOST=127.0.0.1:11434`).

---

## Locked M3 Invariants Verified Offline

- **`M3-CLI-01`:** Standalone CLI (`vektor narrate run|hypothesis`) acquires `~/.vektor/narrator.lock` for a temporary `NarratorWorkerService` when `vektor ui` is not running; `--no-wait` enqueues without claiming background execution after CLI exit.
- **`M3-RUNTIME-01`:** Generation uses non-streaming structured JSON (`stream=False`); total generation latency is authoritative, while any separate streaming TTFT probe is purely informational.
- **`M3-STATUS-01`:** `ready` = validated LLM output (reusable cache hit unless `--force`), `fallback` = LLM responded but failed grounding after max 1 repair retry, `unavailable` = endpoint/model offline or unconfigured, `failed` = internal error or shutdown interruption. All three non-ready states remain retryable.

---

## Automated & Offline Verification (HEAD `448d2a3`)

```powershell
$env:TEMP="D:\tmp"; $env:TMP="D:\tmp"
.venv\Scripts\ruff.exe check src tests
.venv\Scripts\python.exe -m pytest -v
npm --prefix frontend run typecheck
npm --prefix frontend test -- --run
npm --prefix frontend run build
git diff --exit-code m2-c-complete -- src/vektor/core src/vektor/alignment src/vektor/attribution src/vektor/hypothesis src/vektor/coaching src/vektor/storage src/vektor/adapters src/vektor/watcher src/vektor/pipeline.py src/vektor/overlay plugins/openplanet_vektor pyproject.toml uv.lock
```

- **Ruff (`src`, `tests`):** Exit `0` (`All checks passed!`).
- **Pytest:** Exit `0` (`80 passed, 1 warning in 211.54s`).
- **Frontend (`tsc --noEmit`, `vitest --run`, `vite build`):** `7` files / `8` tests passed; production bundle built cleanly.
- **Protected M1 + M2-B + M2-C diff against `m2-c-complete` (`9eaf214`):** `0` lines across `core/`, `alignment/`, `attribution/`, `hypothesis/`, `coaching/`, `storage/`, `adapters/`, `watcher/`, `pipeline.py`, `overlay/`, `plugins/openplanet_vektor/`, `pyproject.toml`, `uv.lock`.
- **MockTransport + Loopback HTTP + SQLite WAL + Playwright UI E2E:** Verified `202` async polling (`queued` -> `ready`), single-flight dedupe, repair retry -> `fallback`, `409 RUN_NOT_ANALYZED`, `422 REMOTE_ENDPOINT_REJECTED`, SHA-256 `is_stale` invalidation, `unavailable` -> `Retry` recovery, and zero LLM calls during watcher `auto_analyze` or `GET /api/overlay/brief`.

---

## Live Local Runtime Acceptance Gate (Verified 2026-11-29)

1. **Loopback runtime (`127.0.0.1:11434/v1`):** **PASS** — Ollama `0.40.19` (`ollama-windows-amd64.zip`, SHA-256 verified) bound cleanly to `127.0.0.1:11434` with `qwen2.5:1.5b` loaded `100% GPU` (`1.2 GB` Ollama allocation, `CONTEXT=4096`, `llamacpp` runner, CUDA 13.1).
2. **`vektor narrate check` + `GET /api/narrator/status`:** **PASS** — Confirmed `endpoint_reachable=true`, `model_available=true`, `available_models=["qwen2.5:1.5b"]`, and `status_code="ready"`.
3. **Structured JSON + `run_debrief` latency (`M3-RUNTIME-01`):** **PASS** — Ollama natively accepted `json_schema` strict mode on all calls. Direct non-streaming client benchmark (`3` warm runs): median **`5,127.9 ms`**, worst **`5,617.2 ms`** (`4,696.8 / 5,127.9 / 5,617.2 ms`; post-load warm-up `18,927.5 ms`; informational streaming TTFT `295.7 / 24.3 / 26.7 ms`). Standalone CLI & FastAPI `202` debrief (`player_base_4`): `status="ready"`, `attempt_count=1`, `grounding.passed=true` (`4,993.92 ms` CLI, `144.9 ms` cache hit, `4,802.84 ms` API). Idle/pre-Trackmania VRAM with `qwen2.5:1.5b` loaded: `1,995–2,008 MiB / 4,096 MiB` (`1,955–1,968 MiB` free). *(Initial first-ever CUDA runner boot after `pull` timed out a `60s` client probe before completing initialization.)*
4. **`hypothesis_verify` + repair/fallback validation:** **PASS** — Verified `SUPPORTED` explanation (`hyp_player_base_4_seg_02_corner_left`) via CLI (`4,038.91 ms`) and FastAPI `202` worker (`4,188.71 ms`): both `status="ready"`, `attempt_count=1`, preserving `SUPPORTED` verdict and numerical thresholds. Truncation stress test (`VEKTOR_LLM_MAX_OUTPUT_TOKENS=128`) triggered 1 bounded repair retry -> `status="fallback"` (`attempt_count=2`, `repair_attempted=true`, `fallback_used=true`, `GROUNDING_REJECTED`); restoring `768` and retrying without `--force` recovered to `status="ready"` (`5,824.01 ms`).
5. **Server stop -> `unavailable` -> restart -> retry (`M3-STATUS-01`):** **PASS** — Stopping Ollama yielded `status_code="endpoint_offline"` on `check` and `status="unavailable"` (`ENDPOINT_OFFLINE`, deterministic report intact) on `run --force`. Missing model tag yielded `status="unavailable"` (`MODEL_UNAVAILABLE`). Restarting Ollama and retrying without `--force` recovered cleanly to `status="ready"` (`7,367.27 ms`).
6. **Live Trackmania (2020) + M2-C overlay + watcher isolation:** **PASS** — Operated Trackmania (`PID 31012`) alongside `vektor ui` (embedded watcher running) and `vektor overlay live` (`DataSender` `127.0.0.1:28765`, `hud=on`, `EiMiPFv_yKXj3IrDaxVwVQhiNR5`):
   - **Watcher ingestion without LLM invocation:** Embedded watcher automatically ingested live runs (`counts_by_status.ingested` increased `6` -> `15`) while Ollama logged **only `GET /v1/models`** and **`0` `POST /v1/chat/completions` requests**, and `~/.vektor/narrator.db` stayed at **`0` rows** throughout driving/ingestion.
   - **VRAM headroom under driving + concurrent post-run narration:** Driving with Trackmania + overlay/watcher used **`3,370 MiB / 4,096 MiB` VRAM** (`593 MiB` free, `496,144 KB` free RAM). **Tightest observed GPU state:** `RTX 3050 4 GB; Trackmania active + narrator generation: 3,763 MiB / 4,096 MiB VRAM, ~200 MiB free` (`ollama ps`: `100% GPU`, `1.2 GB`, `4096` context).
   - **Explicit post-run narration on live Trackmania runs:** Triggering `POST /api/runs/.../narrate` on newly captured run `ds_EiMiPFv_yKXj3IrDaxVwVQhiNR5_1795953556_671` (`18,260 ms`) completed cleanly at `status="ready"` (`attempt_count=1`, `grounding.passed=true`, `18,203.4 ms` cold load, later flagging `is_stale=true` once a second run analysis updated the comparability baseline), and explicit Web UI **Explain Run** on `ds_EiMiPFv_yKXj3IrDaxVwVQhiNR5_1795876574_953` (`19,116 ms`) completed warm at **`7,864.57 ms`** (`7.86s` server log, `status="ready"`, `attempt_count=1`, `grounding.passed=true`, `is_stale=false`). *(With `qwen2.5:1.5b`, occasional sentence repetition appeared in free-text summary fields while structured drills, IDs, and deterministic coaching remained accurate and intact.)*
7. **Protected diff verification prior to tagging `m3-complete`:** **PASS** — `git diff --exit-code m2-c-complete -- <protected paths>` exited `0` (`0` diff).
