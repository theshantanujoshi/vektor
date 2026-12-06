# vektor M2-C Live Runtime Acceptance Checklist

**Historical Gate Record Status (at commit `d109e8c`):** `IMPLEMENTATION COMPLETE / LIVE RUNTIME PENDING`  
**Baseline Tag at Authoring:** `m2-b-complete` (`f9ace94`) — **`m2-c-complete` was gated on passing every item below in real Trackmania 2020 + Openplanet Next.**

> **Reconciliation Note:** Subsequent repository tags show `m2-c-complete` (`9eaf214`) and `m3-complete` (`422ac74a` / `2bd5263`), and live Trackmania + `vektor overlay live` (`Data Sender`) + watcher runtime execution was verified on `2026-11-29` as recorded in [M3_RUNTIME_ACCEPTANCE.md](M3_RUNTIME_ACCEPTANCE.md). The historical checklist below is preserved intact.

---

## Automated & Offline Verification (Completed on `d109e8c`)

- Protected M1 + M2-B diff against `m2-b-complete`: **`0` lines** (`core/`, `alignment/`, `attribution/`, `hypothesis/`, `coaching/`, `storage/`, `adapters/`, `pipeline.py`, `watcher/`).
- No-auto-verify grep (`verify_hypothesis_on_runs` / `evaluate_hypothesis`) in `src/vektor/overlay/` and `plugins/openplanet_vektor/`: **`0` matches**.
- Backend suite (`pytest`), Ruff (`ruff check src tests`), frontend (`typecheck`, Vitest, Vite production build), `vektor demo` parity, and Playwright offline HUD replay checks all pass.

---

## 14-Point Live Game Acceptance Gate

1. Install and launch **Trackmania (2020)** with **Openplanet Next** (`VehicleState` enabled) and link `plugins/openplanet_vektor` under `%USERPROFILE%\OpenplanetNext\Plugins\vektor`.
2. Load a map matching an analyzed comparability context in your local Vektor store (`ruleset = "standard_no_tas"`).
3. Start `vektor ui` (`http://127.0.0.1:8420`).
4. Confirm `overlay.as` fetches `GET /api/overlay/brief?map_uid=...&ruleset=standard_no_tas` (`g_briefSource == "live"`) and writes `%USERPROFILE%\OpenplanetNext\PluginStorage\vektor\briefs\<map_uid>.json`.
5. Confirm `vektor Coaching HUD` appears cleanly during pre-start countdown (`COUNTDOWN`) and active driving (`LIVE`), and auto-hides when leaving the session.
6. Confirm zero `Net::` calls occur while `g_isDrivingActive` is true (active driving frames).
7. Confirm live pace (`Δt`), speed delta (`Δv`), distance (`m`), and lateral offset bar (`Line ±X.X m`) update continuously.
8. Approach a targeted segment (`s >= cue_start_m`) and confirm the lookahead cue banner appears.
9. Cross `s_end_m` (or finish the run on a final-segment cue) and confirm the `2.5 s` `[PASSED]` / `[MISSED]` / `[INFO]` flash appears and expires.
10. Trigger a respawn or off-line excursion (`> 25 m`) and confirm `OverlayStep60Hz` reacquires spatial station (`g_respawnResets`) without corrupting segment accumulators.
11. Cross the finish line and confirm an asynchronous brief refresh fires only after the `>= 2.5 s` post-finish cooldown.
12. Confirm `runs\<map_uid>\<run_id>.jsonl` produced alongside the HUD ingests cleanly via `vektor watch` / `vektor ingest` without schema breakage.
13. Confirm no hypothesis transitions out of `PROPOSED` / `TESTING` automatically (`followup_run_ids` unchanged until explicit operator `vektor verify` or UI Verify click).
14. Inspect Openplanet `F3` log output for zero AngelScript errors, balanced ImGui `Begin`/`End`/`PopStyleColor` calls, and negligible frame-time overhead.
