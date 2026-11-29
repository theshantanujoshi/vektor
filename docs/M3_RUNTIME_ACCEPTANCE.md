# vektor M3 Live Local Runtime Acceptance Checklist

**Current Status:** `IMPLEMENTATION COMPLETE / LIVE RUNTIME PENDING`  
**Baseline Frozen Tag:** `m2-c-complete` (`9eaf214`) — **`m3-complete` must not be created or moved until every Live Local Runtime item below passes on a real local Ollama or `llama.cpp llama-server` endpoint.**

---

## Locked M3 Invariants Verified Offline

- **`M3-CLI-01`:** Standalone CLI (`vektor narrate run|hypothesis`) acquires `~/.vektor/narrator.lock` for a temporary `NarratorWorkerService` when `vektor ui` is not running; `--no-wait` enqueues without claiming background execution after CLI exit.
- **`M3-RUNTIME-01`:** Generation uses non-streaming structured JSON (`stream=False`); total generation latency is authoritative, while any separate streaming TTFT probe is purely informational.
- **`M3-STATUS-01`:** `ready` = validated LLM output (reusable cache hit unless `--force`), `fallback` = LLM responded but failed grounding after max 1 repair retry, `unavailable` = endpoint/model offline or unconfigured, `failed` = internal error or shutdown interruption. All three non-ready states remain retryable.

---

## Automated & Offline Verification

Run the full Automated Offline Gate from `D:\vektor`:

```powershell
$env:TEMP="D:\tmp"; $env:TMP="D:\tmp"
.venv\Scripts\ruff.exe check src tests
.venv\Scripts\python.exe -m pytest -v
npm --prefix frontend run typecheck
npm --prefix frontend test -- --run
npm --prefix frontend run build
git diff --exit-code m2-c-complete -- src/vektor/core src/vektor/alignment src/vektor/attribution src/vektor/hypothesis src/vektor/coaching src/vektor/storage src/vektor/adapters src/vektor/watcher src/vektor/pipeline.py src/vektor/overlay plugins/openplanet_vektor
```

- **Protected M1 + M2-B + M2-C diff against `m2-c-complete`:** `0` lines across `core/`, `alignment/`, `attribution/`, `hypothesis/`, `coaching/`, `storage/`, `adapters/`, `watcher/`, `pipeline.py`, `overlay/`, `plugins/openplanet_vektor/`.
- **MockTransport + Loopback HTTP + SQLite WAL + Playwright UI E2E:** Verified `202` async polling (`queued` -> `ready`), single-flight dedupe, repair retry -> `fallback`, `409 RUN_NOT_ANALYZED`, `422 REMOTE_ENDPOINT_REJECTED`, SHA-256 `is_stale` invalidation, `unavailable` -> `Retry` recovery, zero LLM calls during watcher `auto_analyze` and `GET /api/overlay/brief`.

---

## Live Local Runtime Acceptance Gate (Required Before `m3-complete`)

1. Start a local OpenAI-compatible runtime bound to loopback (`127.0.0.1`), e.g. Ollama (`http://127.0.0.1:11434/v1`) or `llama.cpp llama-server` (`http://127.0.0.1:8080/v1`), with a 3B–8B quantized open-weight model loaded.
2. Run `uv run vektor narrate check --model <model_id>` (and inspect `GET /api/narrator/status`) to confirm `endpoint_reachable=true`, model listed in `/v1/models`, and `status_code="ready"`.
3. Generate a grounded post-run debrief via CLI (`uv run vektor narrate run <run_id> --model <model_id>`) and Web UI (**Explain Run**): confirm `status="ready"`, grounding passes cleanly, and record **total generation latency** (`latency_ms`) per `M3-RUNTIME-01` (any separate streaming TTFT benchmark is informational only).
4. Verify a hypothesis explicitly (`uv run vektor verify ...` or Web UI **Verify Hypothesis**) and confirm **Explain Outcome** (`uv run vektor narrate hypothesis <hyp_id>`) produces `status="ready"` preserving the deterministic verdict (`SUPPORTED` / `REFUTED` / etc.) and thresholds.
5. Stop the local LLM server, trigger **Regenerate** / `vektor narrate run <run_id> --force`, and confirm graceful `status="unavailable"` with deterministic coaching intact; restart the server and verify **Retry** recovers to `status="ready"` (`M3-STATUS-01`).
6. Launch Trackmania (2020) alongside `uv run vektor ui` and `uv run vektor overlay live`, inspect `nvidia-smi` / Windows Task Manager commit memory & VRAM headroom, and confirm **zero** LLM requests fire automatically during driving or `vektor watch` ingestion.
7. Confirm `git diff --exit-code m2-c-complete -- <protected paths>` remains `0` lines before creating tag `m3-complete`.
