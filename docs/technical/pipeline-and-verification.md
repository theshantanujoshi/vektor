# Alignment, Attribution, Verification & Narrator Pipeline

Technical reference for Vektor's deterministic analytical math (`m3-complete` frozen core), pre-commit Slice 1 lifecycle guards in `pipeline.py`, and M3 local LLM narrator grounding.

---

## 1. Spatial Alignment & Segment Modeling ([`src/vektor/alignment/`](../../src/vektor/alignment))

- **`TrackGeometry` & `ReferenceLine` ([`track_geometry.py`](../../src/vektor/alignment/track_geometry.py)):** Physical corridor geometry (`s_grid_m`, centerline points/tangents/normals, `corridor_half_width_m`, curvature, surface types) is separated from valid racing lines (`valid_lines: tuple[ReferenceLine, ...]`). Multiple fast reference lines on the same map remain distinct so valid alternative lines inside the corridor are not mislabeled as `route_divergence`.
- **`align_run_to_track` ([`spatial.py`](../../src/vektor/alignment/spatial.py)):** Aligns `RawObservation` trajectories spatially along track station `s_m`, identifies `RouteDivergenceInterval` sections outside corridor tolerances, handles DNF / partial runs cleanly without out-of-bounds failures, and segments trajectories (`segments.py`, `TrackSegment`).

---

## 2. Deterministic Attribution & Coaching ([`src/vektor/attribution/`](../../src/vektor/attribution), [`src/vektor/coaching/`](../../src/vektor/coaching))

- **Deficit, Onset & Carryover Decomposition (`detectors.py`, `engine.py`):**
  - `extract_factor_scores()`, `detect_deficit_onset()`, and `estimate_carryover_vs_intrinsic()` quantify bounded deficit estimates (`deficit_ms_low <= deficit_ms_median <= deficit_ms_high`), pinpoint upstream deficit onset (`onset_s_m`, `onset_offset_before_segment_m`), and rank `primary_factor` vs `alternative_factors` with `SupportLabel` confidence (`attribute_performance_gaps()`).
  - `compute_segment_outcomes()` rolls frame metrics into segment-level speeds, path length, lateral offset, incidents, and `valid_segment`.
- **Hypothesis & Drill Composer ([`composer.py`](../../src/vektor/coaching/composer.py)):** Emits falsifiable `CoachingHypothesis` candidates tied to a single segment, `attribution_id`, quantitative `BehaviorPredicate` targets, and baseline run history (`baseline_run_ids`).

---

## 3. Empirical Hypothesis Verification (`evaluate_hypothesis` & `verify_hypothesis_on_runs`)

Entry points: [`evaluate_hypothesis`](../../src/vektor/hypothesis/loop.py) and [`verify_hypothesis_on_runs`](../../src/vektor/pipeline.py).

- **Deterministic Verification Rules ([`loop.py`](../../src/vektor/hypothesis/loop.py)):**
  - Defaults: `min_adhered_runs=2`, `min_practical_ms=25.0`, `min_practical_ratio=0.005`, `exit_speed_tolerance_kmh=1.0`.
  - Requires empirical improvement to exceed empirical baseline 95% noise bounds (`t95` / small-sample fallback) plus practical thresholds while preserving exit speed tolerances (`exit_speed_preserved`).
  - Terminal verdicts: `SUPPORTED`, `REFUTED`, `NOT_EXECUTED`, `INCONCLUSIVE`.
- **Slice 1 Lock & Authenticity Guarantees (`pipeline.py`):**
  - Heavy alignment/evaluation runs outside locks.
  - Before `analyze_run_against_references()` or `verify_hypothesis_on_runs()` persists results, it acquires `lifecycle_operation_lock(store.base_dir)`, checks `assert_runs_not_deleting()`, excludes soft-excluded (`RunExcludedError`) or promoted candidate (`RunLifecycleEligibilityError`) runs, and recomputes `_hypothesis_verification_basis()` digests across the hypothesis, backing attribution/snapshot rows, and run `.npz` / SQLite data. Any mid-flight mutation aborts with zero DB writes.
  - Terminal verdict writes via `store.save_hypothesis()` require an unconsumed, context-scoped `_VerifiedVerdictGrant` obtained strictly through `_claim_verified_verdict_issuer()` inside `verify_hypothesis_on_runs()`. Direct `transition_hypothesis_status()` calls targeting terminal statuses always raise `ValueError`.

---

## 4. M3 Local LLM Narrator ([`src/vektor/narrator/`](../../src/vektor/narrator))

All M3 narrator components are **Implemented / Verified / Frozen** at `m3-complete`:

- **Explicit Invocation Only:** Runs strictly from `vektor narrate run|hypothesis` CLI commands or `/api/runs/{id}/narrate` & `/api/hypotheses/{id}/narrate`. Watcher auto-analyze and `GET /api/overlay/brief` make zero LLM calls.
- **Privacy & Structured JSON (`client.py`):** Connects to OpenAI-compatible HTTP endpoints (default `http://127.0.0.1:11434/v1`). Non-loopback URLs fail unless `allow_remote=True` (`422 REMOTE_ENDPOINT_REJECTED`). Uses non-streaming JSON (`stream=False`, `PROMPT_VERSION = "m3.v1"`).
- **Deterministic Grounding & Repair (`validator.py`):** Validates `RunDebriefOutput` / `HypothesisVerifyOutput` (`VALIDATOR_VERSION = "m3.v1"`) against payload IDs, verdict status (blocks unnegated confirmation claims when unverified), and grounded numbers. On grounding rejection, executes at most **1 bounded repair retry** (`build_repair_messages`); if still ungrounded, persists `status="fallback"` alongside the intact deterministic data.
- **Worker & CLI Coordination (`worker.py`, `locking.py`):** `NarratorWorkerService` polls `narrator.db` (`poll_interval_s=0.25`) under `~/.vektor/narrator.lock`. When `vektor ui` does not own the lock, `vektor narrate --wait` (`M3-CLI-01`) acquires a temporary worker under the same lock cleanly.
- **Status Outcomes (`NarrationStatus`):** `queued`, `running`, `ready` (reusable cache hit per `input_hash` unless `--force`), `fallback`, `unavailable`, `failed` (`fallback`, `unavailable`, and `failed` all remain retryable).

---

## 5. M2-C Overlay Compilation & State Machine ([`src/vektor/overlay/`](../../src/vektor/overlay))

- **`compile_overlay_brief()` (`compiler.py`):** Selects the pinned `(comparability_key, hypothesis_id)` cue plus active `PROPOSED` / `TESTING` cues (max `3` cues, default `lookahead_m=120.0`) strictly inside `(map_uid, ruleset)`.
- **`OverlayStateMachine` (`runtime.py`):** Tracks live spatial station, lookahead cues, `2.5 s` post-segment feedback flashes (`[PASSED]`, `[MISSED]`, `[INFO]`), and `> 25 m` respawn reacquisition (`respawn_deviation_m=25.0`) without network calls or automatic hypothesis verification.
