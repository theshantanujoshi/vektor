# Telemetry & Overlay Brief Formats

> For canonical 5-layer domain schemas (`RawObservation` -> `PerformanceAttribution`), TMDojo/TMTAS imports, and non-ML `PublicSourcePolicy` rules, see [Run Ingestion & Canonical Data Model](technical/ingestion-and-schema.md).

## Openplanet JSONL

Capture files default to this location.

```text
%USERPROFILE%\OpenplanetNext\PluginStorage\vektor\runs\<map_uid>\<run_id>.jsonl
```

- Native Openplanet plugin ([`main.as`](../plugins/openplanet_vektor/main.as)) records privately to `.jsonl.part` and publishes `op_<map_uid>_...jsonl` after closing the result footer.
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

### Observation lines

Each observation line carries a nonnegative race time in milliseconds. The native plugin targets a 60 Hz cadence. The Data Sender bridge writes received samples with increasing race times. [Native plugin](../plugins/openplanet_vektor/main.as) · [Data Sender bridge](../src/vektor/overlay/datasender.py)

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

End each record with a newline and include at least two observations. The watcher can retry an incomplete trailing line while a file is settling. A syntactically valid capture with fewer than two samples can receive an `ignored` receipt. [Readiness checks](../src/vektor/watcher/readiness.py)

### Result footer and finish evidence

Captures close with a metadata record after their observation lines:

```json
{"type":"metadata","completed":true,"finish_time_ms":23647}
```

`finish_time_ms` is the game's official elapsed finish time, not the final received
sample or a wall clock. It is accepted only with explicit `completed: true` and a
finite integer in `[0, 2147483647)`. Openplanet's optional MLFeed Race Data dependency
supplies this evidence; an unavailable result is not invented. Native captures without
a matching MLFeed result, including unsupported ghost results, close incomplete.
Enable MLFeed Race Data for the native plugin, or record through the Data Sender
bridge. The Data Sender
bridge waits briefly for checkpoint results that arrive after the vehicle finish flag.

An abandoned recording closes with `completed: false`. Older imports without explicit
completion evidence remain incomplete and ineligible for finished-lap comparisons.
The observation timestamps retain their nonnegative race-clock origin. If an official
finish is absent, the stored sample span is diagnostic elapsed telemetry, not an
assertion of the game's finish time.

---

## Compiled overlay brief (`GET /api/overlay/brief`)

Compiled read-only by [`compile_overlay_brief`](../src/vektor/overlay/compiler.py) (`OverlayBrief`):

- **Isolation:** Always scoped to `(map_uid, ruleset)` (`standard_no_tas` by default) so `tas` and `standard_no_tas` contexts never mix.
- **`track_points`:** Resampled 3D track corridor spine (`s_m`, `x`, `y`, `z`, `nx`, `nz`, `corridor_half_width_m`, `ref_t_ms`, `ref_speed_kmh`, `ref_lateral_offset_m`).
- **`segments`:** Segment boundaries (`segment_id`, `s_start_m`, `s_end_m`, `ref_elapsed_ms`, `dominant_surface`).
- **`cues` (max `3`):** Prioritized active coaching cues (`cue_start_m = max(0, min(onset_s_m, s_start_m) - lookahead_m)`, `short_drill`, and full multi-predicate `predicates` array carrying `live_supported`).
- **Cached offline copy:** Openplanet stores the last HTTP `200` response at `PluginStorage\vektor\briefs\<map_uid>.json`.

## Additional input formats

`load_telemetry_file()` in [`ingest.py`](../src/vektor/adapters/trackmania/ingest.py) also accepts:

- **Openplanet JSON** (`.json` / `.jsonl` / `.ndjson`)
- **TMDojo exports** (`load_tmdojo_telemetry()` supporting `.csv` and `.json`)
- **TMTAS Exchange exports** (ingested with `ruleset="tas"` isolation and `PublicSourcePolicy`)
