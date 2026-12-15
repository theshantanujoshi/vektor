# M4 runtime acceptance

This record describes the M4 verification run for the practice store, staged deletion, HTTP and CLI workflows, and the Practice workstation. The work started from `de140c37619216bd08898a5f7f56b5ff2191049d`. The live check used the Data Sender recorder with the HUD disabled and covered capture, ingestion and practice operations. The offline checks covered eligible progression and recorded HUD replay.

## Offline verification

| Gate | Result |
| --- | --- |
| Slice 1 baseline | 102 Python tests passed before implementation. |
| Full Python suite | 176 passed in 342.38 seconds on the current working tree (isolated `VEKTOR_HOME` and `--basetemp`, up from 175 with `test_datasender_bridge.py` at 5 tests). The only warning was the Starlette TestClient deprecation. |
| Ruff lint | `ruff check src tests` passed with zero issues. |
| Practice unit suites | 76 passed across 6 files (`11` service, `15` cohorts, `17` pins, `12` fingerprint and tombstone, `12` state machines, `9` watcher CAS). |
| Practice HTTP | 5 tests passed with the Starlette TestClient deprecation warning. They cover session and cohort workflows, readiness errors, pending deletion fences, live pin clearing, and raw-hash upload tombstones. |
| Practice CLI | All 4 integration tests passed, including cohort creation, staging, and verification entirely through the CLI. |
| Frontend | TypeScript (`tsc --noEmit`), the production Vite build, and Vitest (`18` tests across `8` files with one thread worker) passed on the current working tree. The earlier static UI check (`detect.mjs`) reported `0` findings prior to the latest display-label updates. |
| Workstation against the local API | Recorded in the prior M4 verification run at `1440×900`, `1280×800`, `1024×768`, `640×800`, and `390×844` (empty state, synthetic analysis, telemetry scrub/segment selection, Recorded HUD preview replay, uploaded copies of both live captures, and Practice sessions/curation/progression) with zero horizontal overflow and zero console or page errors; not re-executed after the uncommitted UI label and HUD changes. |
| Frozen paths | The M1–M3 analytics/adapter/narrator modules (`core/`, `alignment/`, `attribution/`, `hypothesis/`, `coaching/`, `adapters/`, `narrator/`), `watcher/locking.py`, `watcher/readiness.py`, `plugins/openplanet_vektor/main.as`, and `uv.lock` exited `0` with empty diffs against `m3-complete`. In the current working tree, `src/vektor/overlay/hud_window.py` and `plugins/openplanet_vektor/overlay.as` carry the subsequent compact dark HUD and readable-label updates (live in-game HUD verification pending); all other `src/vektor/overlay/` files match `0ada3b7`, and the pre-existing blank-line edit in `pyproject.toml` remains untouched. |

The offline and focused suites run with isolated directories on `D:`. Previous standalone browser audit artifacts also remain in `D:\tmp\vektor-m4-offline-e2e-9b8da8b8bdbc4ba3a057fbf1d7a63016`.

```powershell
.\.venv\Scripts\python.exe -m ruff check src tests
.\.venv\Scripts\python.exe -m pytest tests --basetemp $pytestTmp
npm.cmd --prefix frontend run typecheck
npm.cmd --prefix frontend test -- --run --pool=threads --maxWorkers=1
npm.cmd --prefix frontend run build
```

Use a fresh `VEKTOR_HOME` and `$pytestTmp` for reruns. The browser audit evidence is under `D:\tmp\vektor-m4-offline-e2e-9b8da8b8bdbc4ba3a057fbf1d7a63016`. It includes the Playwright runner, four screenshots, and `viewport-results.json`.

## Isolated Trackmania verification

On 2026-12-08, Openplanet DataSender captured two completed laps on map `VSzuC66VNPPuo6RwjFKqAZmB1_1`. The standalone watcher ingested both into comparability group `996a772a12d9aeca`.

| Capture | Ingested time | Inferred wall impacts | SHA-256 |
| --- | --- | --- | --- |
| `ds_VSzuC66VNPPuo6RwjFKqAZmB1_1_1796749351_484` | 20.364 s | 23 | `4d6582f97fe890fad6f7e3d6835141a40345728c3435a29c6b6972acae2167ee` |
| `ds_VSzuC66VNPPuo6RwjFKqAZmB1_1_1796749389_109` | 20.315 s | 18 | `1a3acd2930269243686847b76293330b49ae82bbd78e2bbc00250cbf1ed578ad` |

Both laps were assigned to the same practice session. Run exclusion and restoration changed the second run's curation status. Both laps were excluded from personal-best progression under the existing wall-impact eligibility rule. The offline progression tests cover a valid run entering and leaving progression as curation changes.

Staged deletion removed the second run from the scratch database and unlinked its observation archive. The tombstone blocked a direct reimport. Restoring it requeued the original capture, and the watcher ingested it again and assigned it to the open session automatically. Both raw capture hashes matched their original values.

The verification script and machine-readable results are `verify-two-finishes.py` and `live-practice-results.json` in `D:\tmp\vektor-m4-live-aa48d320ad6d41f89dca5be61c5e37ed`.

### Earlier attempts

The Trackmania process loaded Openplanet DataSender on `127.0.0.1:28765`. The recorder connected and received idle telemetry, including map UID `ypPmohQofd72MyTsIsijKfrJH98`, before the game closed. The recorder was configured for `D:\tmp\vektor-m4-live-aa48d320ad6d41f89dca5be61c5e37ed\captures`, and a standalone watcher was scoped to that folder. No completed live captures reached the watcher during this run.

Windows Application Error logged two access violations in `Trackmania.exe` version `2026.2.2.1751` on 2026-12-08 at 21:45:50 and 21:51:18 local time. Both attempts received the map identifier and ended with zero saved laps. The exception code was `0xc0000005`. The operator reported recurring video-memory exhaustion on the laptop. The isolated recorder and watcher were stopped after verifying that the capture directory and run database were empty.

A later attempt on map `kG3Rv5UyAgqu9e05ive6SIOei59` received live driving samples and wrote temporary captures. The recorder's timed session ended with zero finalized JSONL captures. The recorder was restarted for the next attempt.

### Reproduce the live check

1. Check that DataSender writes two finished JSONL files and the isolated watcher ingests both into the same comparability group.
2. Open a practice session after ingesting the first run and assign that run. Verify automatic assignment on the next capture. Assign both runs manually if they finish before the session opens.
3. Verify curation and progression eligibility. Delete one scratch run, confirm that reimport is blocked, then restore its tombstone and verify watcher reimport.
4. Record the map UID, capture hashes, watcher outcomes, and practice reports in this record.

The live gate used two completed game captures. The browser checks also exercised synthetic runs eligible for progression and imported copies of the real captures.
