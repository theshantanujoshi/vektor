# Run Ingestion & Canonical Data Model

Authoritative technical reference for Vektor's ingestion pipeline, Trackmania adapters, `PublicSourcePolicy`, and 5-layer Pydantic domain schema (`m3-complete` frozen core + Slice 1 ingestion tombstone gate).

---

## 1. Ingestion Pipeline (`ingest_run`)

Entry point: [`ingest_run`](../../src/vektor/pipeline.py) (`vektor.pipeline.ingest_run`).

1. **Adapter Dispatch:** Looks up the `game` identifier (default `trackmania_2020`) in `default_registry()` (`AdapterRegistry`).
2. **Capture Parsing (`ingest.py`):**
   - `load_telemetry_file()` in [`src/vektor/adapters/trackmania/ingest.py`](../../src/vektor/adapters/trackmania/ingest.py) parses Openplanet `.jsonl` / `.ndjson` / `.json` and TMDojo `.csv` / `.json` via `load_tmdojo_telemetry()`.
   - `context_overrides` (`map_or_seed`, `ruleset`, `patch`) and explicit `run_id` / `player_id` / `is_reference` flags are applied before persistence.
3. **M4 Slice 1 Tombstone & Pending-Delete Gate:**
   - Acquires `lifecycle_operation_lock(store.base_dir)`.
   - Computes canonical telemetry digest (`compute_canonical_telemetry_sha256(run)`) and invokes `check_ingestion_tombstone(store.base_dir, run, path, precomputed_telemetry_sha256=...)`. Raises `DeletedRunTombstoneError` on an active tombstone hit or `TombstoneReadinessError` if `practice.db` is partially initialized.
   - Invokes `assert_runs_not_deleting(store.base_dir, [run.run_id])`; raises `RunPendingDeletionError` if an in-flight deletion owns that `run_id`.
4. **Persistence:** Calls `store.save_run(run)` to write SQLite metadata and compressed `.npz` telemetry frames.

For wire specifications of Openplanet captures and `OverlayBrief`, see [Telemetry & Overlay Brief Formats](../telemetry_format.md).

---

## 2. Public Reference Clients & Non-ML Licensing (`public_refs.py`)

Implemented in [`src/vektor/adapters/trackmania/public_refs.py`](../../src/vektor/adapters/trackmania/public_refs.py):

- **`TrackmaniaPublicClient`:** Fetches metadata and optional replay artifacts from TrackmaniaExchange (`fetch-tmx`) and TMTAS Exchange (`tas` ruleset isolated from `standard_no_tas`). Automated tests verify this client under `httpx.MockTransport` (`mocked HTTP`).
- **`PublicSourcePolicy`:** Every public benchmark artifact records:
  - `origin_url: str`
  - `retrieved_at: str`
  - `license_name: str`
  - `allowed_uses: list[str]` (`["benchmark_comparison"]`)
  - `ml_training_allowed: bool` (`False` enforced)
- **`inspect_gbx_header` / `GbxHeaderInfo`:** Extracts Trackmania GBX container metadata/XML headers only and explicitly marks `telemetry_extraction_supported = False` on binary `.Replay.Gbx` frame payloads.

---

## 3. Canonical 5-Layer Schema ([`src/vektor/core/schema.py`](../../src/vektor/core/schema.py))

All layers attach explicit `Provenance` (`source: DataSource`, `adapter_id`, `adapter_version`, `confidence`, `evidence_refs`, `note`).

```text
Layer 1: RawObservation       (obs_id, run_id, seq, t_ms, pos, vel, speed_ms, heading, up, inputs, extras)
Layer 2: NormalizedEvent      (event_id, run_id, t_start_ms, t_end_ms, s_start_m, s_end_m, event_type, attributes)
Layer 3: InferredDecision     (decision_id, run_id, segment_id, t_start_ms, t_end_ms, s_start_m, s_end_m, decision_type, label, parameters)
Layer 4: SegmentOutcome       (outcome_id, run_id, segment_id, segment_kind, s_start_m, s_end_m, elapsed_ms, entry/min/exit speed_kmh, path_length_m, mean_abs_lateral_offset_m, incident_count, valid_segment, metrics)
Layer 5: PerformanceAttribution (attribution_id, target_run_id, reference_run_ids, comparability_key, segment_id, rank, support_label, deficit_ms_low/median/high, onset_s_m, onset_offset_before_segment_m, primary_factor, alternative_factors, sample_size_refs, sample_size_player_history, evidence_metrics, explanation_summary)
```

### Supporting Root Models & Enumerations

- **`CanonicalRun`:** Combines `run_id`, `player_id`, `created_at`, `context: RunContext`, `observations`, `events`, `decisions`, and `outcome: RunOutcome` (`total_time_ms`, `completed`, `respawn_count`, `valid_run`, `segment_outcomes`).
- **`AttributionFactor`:** `route_divergence`, `incident_respawn`, `entry_carryover`, `braking_profile`, `line_geometry`, `throttle_deficit`, `steering_slip_instability`, `unexplained`.
- **`CoachingHypothesis`:** Binds `hypothesis_id`, `comparability_key`, `segment_id`, `attribution_id`, `statement`, `expected_gain_ms_low`, `expected_gain_ms_high`, `target_predicates: list[BehaviorPredicate]` (`metric_key`, `operator`, `target_low`, `target_high`, `baseline_value`, `unit`), `recommended_drill`, `status: HypothesisStatus` (`proposed`, `testing`, `supported`, `refuted`, `not_executed`, `inconclusive`), `baseline_run_ids`, `followup_run_ids`, `track_snapshot_id`, `evaluation_summary`, and `provenance`.

---

## 4. Comparability Isolation (`RunContext.comparability_key()`)

`RunContext.comparability_key()` computes a 16-hex-character SHA-256 prefix over lowercased, stripped fields:

```text
game | category | ruleset | map_or_seed | patch | timing_method
```

Player runs, reference runs, `track_snapshots`, hypotheses, overlay briefs, and content-based deletion tombstones are isolated strictly within their `comparability_key` (for instance, `standard_no_tas` and `tas` runs on the same map never share baselines or snapshots).
