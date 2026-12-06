# Telemetry & Overlay Brief Formats

> For canonical 5-layer domain schemas (`RawObservation` -> `PerformanceAttribution`), TMDojo/TMTAS imports, and non-ML `PublicSourcePolicy` rules, see [Run Ingestion & Canonical Data Model](technical/ingestion-and-schema.md).

## 1. Openplanet 60 Hz Capture JSONL (`main.as` / `datasender.py` → `ingest.py`)

Each captured run is written to:

```text
%USERPROFILE%\OpenplanetNext\PluginStorage\vektor\runs\<map_uid>\<run_id>.jsonl
```

- Native Openplanet plugin ([`main.as`](../plugins/openplanet_vektor/main.as)) writes `op_<map_uid>_...jsonl` captures.
- Starter-Access `Data Sender` bridge (`vektor overlay live`) writes via `.jsonl.part` -> atomic rename to `ds_<map_uid>_<epoch>_<ms>.jsonl` (in `%USERPROFILE%\OpenplanetNext\PluginStorage\vektor\runs\<map_uid>\` by default, or under `--capture-dir`).

### Line 1: Metadata Header

```json
{
  "type": "metadata",
  "run_id": "op_UID_1732700000_123",
  "map_uid": "UID",
  "map_name": "Track Name",
  "player_id": "local_player",
  "game_version": "2026",
  "ruleset": "standard_no_tas",
  "is_spectated_ghost": false
}
```

- When spectating a ghost (`IsSpectatingGhost(app) == true`), `player_id` is `"spectated_ghost"` and `is_spectated_ghost` is `true`, allowing watcher `auto` mode to classify the capture as a comparable reference run.

### Subsequent Lines: 60 Hz Vehicle Samples (`1000.0f / 60.0f` ms cadence)

Each observation line records monotonically increasing `t_ms >= 0`:

| Field | Type | Description |
|---|---|---|
| `t_ms` | `int` | Race clock time in milliseconds (`>= 0`) |
| `pos` | `[x, y, z]` | World position in meters |
| `vel` | `[vx, vy, vz]` | World velocity vector (`m/s`) |
| `speed_ms` | `float` | Scalar world speed (`m/s`) |
| `heading` | `[x, y, z]` | Vehicle forward direction vector |
| `up` | `[x, y, z]` | Vehicle up vector |
| `steer` | `float` | Normalized steering input (`[-1.0, 1.0]`) |
| `throttle` | `float` | Gas pedal input (`[0.0, 1.0]`) |
| `brake` | `float` | Brake pedal input (`[0.0, 1.0]`) |
| `gear` | `int` | Current transmission gear |
| `rpm` | `float` | Engine RPM via `VehicleState::GetRPM(vis)` |
| `fl_slip`..`rr_slip` | `float` | Per-wheel slip coefficient |
| `fl_surface`..`rr_surface` | `string` | Ground contact material label (`Asphalt`, `Dirt`, `Grass`, `Ice`, `Plastic`, `Wood`, `Air`, etc.) |
| `ground_contact` | `bool` | `true` when any wheel reports valid surface contact |

Files must end cleanly with a newline (`\n`) and contain at least `2` valid observation samples for readiness ingestion; `< 2` valid sample runs are marked `ignored` rather than `failed`.

---

## 2. M2-C Compiled Overlay Brief (`GET /api/overlay/brief`)

Compiled read-only by [`compile_overlay_brief`](../src/vektor/overlay/compiler.py) (`OverlayBrief`):

- **Isolation:** Always scoped to `(map_uid, ruleset)` (`standard_no_tas` by default) so `tas` and `standard_no_tas` contexts never mix.
- **`track_points`:** Resampled 3D track corridor spine (`s_m`, `x`, `y`, `z`, `nx`, `nz`, `corridor_half_width_m`, `ref_t_ms`, `ref_speed_kmh`, `ref_lateral_offset_m`).
- **`segments`:** Segment boundaries (`segment_id`, `s_start_m`, `s_end_m`, `ref_elapsed_ms`, `dominant_surface`).
- **`cues` (max `3`):** Prioritized active coaching cues (`cue_start_m = max(0, min(onset_s_m, s_start_m) - lookahead_m)`, `short_drill`, and full multi-predicate `predicates` array carrying `live_supported`).
- **Cached offline copy:** Openplanet stores the last HTTP `200` response at `PluginStorage\vektor\briefs\<map_uid>.json`.

## 3. Additional Supported Input Formats

`load_telemetry_file()` in [`ingest.py`](../src/vektor/adapters/trackmania/ingest.py) also accepts:

- **Openplanet JSON** (`.json` / `.jsonl` / `.ndjson`)
- **TMDojo exports** (`load_tmdojo_telemetry()` supporting `.csv` and `.json`)
- **TMTAS Exchange exports** (ingested with `ruleset="tas"` isolation and `PublicSourcePolicy`)
