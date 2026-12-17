"""Unit tests for M1-B real-format Trackmania telemetry loaders (Openplanet, TMDojo, TMTAS)."""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path

from vektor.adapters.trackmania.adapter import TrackmaniaAdapter
from vektor.adapters.trackmania.ingest import (
    _normalize_surface,
    load_openplanet_jsonl,
    load_telemetry_file,
    load_tmdojo_telemetry,
)
from vektor.core.schema import DataSource
from vektor.pipeline import analyze_run_against_references, ingest_run
from vektor.storage.store import LocalRunStore


def _simulate_openplanet_frames(
    *,
    overbrake: bool = False,
) -> list[dict[str, object]]:
    frames: list[dict[str, object]] = []
    s = 0.0
    speed = 28.0
    theta = 0.0
    x = 0.0
    z = 0.0
    dt = 1.0 / 60.0
    seq = 0
    while s < 340.0 and seq < 1200:
        t_ms = round(seq * dt * 1000.0)
        in_turn = 140.0 <= s <= 230.0
        kappa = 0.022 if in_turn else 0.0
        braking = 1.0 if (130.0 <= s <= (195.0 if overbrake else 152.0)) else 0.0
        throttle = 0.0 if braking > 0 else 1.0
        steer = 0.65 if in_turn else 0.0
        accel = 13.0 * throttle - 25.0 * braking - 0.0012 * (speed**2)
        speed = max(14.0, min(72.0, speed + accel * dt))
        vx = speed * math.sin(theta)
        vz = speed * math.cos(theta)
        surface = "DirtRoad" if 240.0 <= s <= 310.0 else "Asphalt"
        frames.append(
            {
                "t_ms": t_ms,
                "pos": [round(x, 4), 0.5, round(z, 4)],
                "vel": [round(vx, 4), 0.0, round(vz, 4)],
                "speed_ms": round(speed, 4),
                "heading": [round(math.sin(theta), 4), 0.0, round(math.cos(theta), 4)],
                "up": [0.0, 1.0, 0.0],
                "steer": steer,
                "throttle": throttle,
                "brake": braking,
                "gear": min(5, 1 + int(speed // 15.0)),
                "rpm": 7200.0,
                "fl_slip": 0.12 if in_turn else 0.02,
                "fr_slip": 0.14 if in_turn else 0.02,
                "rl_slip": 0.10 if in_turn else 0.01,
                "rr_slip": 0.11 if in_turn else 0.01,
                "fl_surface": surface,
                "ground_contact": True,
            }
        )
        ds = speed * dt
        s += ds
        theta += kappa * ds
        x += vx * dt
        z += vz * dt
        seq += 1
    return frames


def _write_openplanet_jsonl(
    path: Path,
    *,
    run_id: str,
    map_uid: str,
    overbrake: bool = False,
) -> int:
    meta = {
        "type": "metadata",
        "run_id": run_id,
        "map_uid": map_uid,
        "map_name": "Spring 2026 - 01",
        "player_id": "op_player",
        "game_version": "2026.1.0",
        "ruleset": "standard_no_tas",
        "is_spectated_ghost": not overbrake,
    }
    frames = _simulate_openplanet_frames(overbrake=overbrake)
    # This synthetic driver reaches its modeled finish at the final frame.
    meta.update(completed=True, finish_time_ms=frames[-1]["t_ms"])
    lines = [json.dumps(meta), *(json.dumps(f) for f in frames)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(frames)


def _write_tmdojo_csv(path: Path) -> None:
    headers = [
        "currentRaceTime",
        "position.x",
        "position.y",
        "position.z",
        "velocity.x",
        "velocity.y",
        "velocity.z",
        "speed",
        "inputSteer",
        "wheelAngle",
        "gasAndBrake",
        "engineRpm",
        "engineCurGear",
        "up.x",
        "up.y",
        "up.z",
        "dir.x",
        "dir.y",
        "dir.z",
        "fLGroundContactMaterial",
        "fLSlipCoef",
        "fLDamperLen",
        "fRGroundContactMaterial",
        "fRSlipCoef",
        "fRDamperLen",
        "rLGroundContactMaterial",
        "rLSlipCoef",
        "rLDamperLen",
        "rRGroundContactMaterial",
        "rRSlipCoef",
        "rRDamperLen",
    ]
    rows = [
        # Frame 0: gas only (1), Asphalt
        [0, 0.0, 0.0, 0.0, 0.0, 0.0, 25.0, 25.0, 0.0, 0.0, 1, 6500.0, 2,
         0.0, 1.0, 0.0, 0.0, 0.0, 1.0,
         "Asphalt", 0.02, 0.12, "Asphalt", 0.02, 0.12,
         "Asphalt", 0.01, 0.12, "Asphalt", 0.01, 0.12],
        # Frame 1: both gas+brake (3), DirtRoad
        [17, 0.0, 0.0, 0.43, 0.0, 0.0, 25.5, 25.5, 0.35, 0.15, 3, 6600.0, 2,
         0.0, 1.0, 0.0, 0.0, 0.0, 1.0,
         "DirtRoad", 0.24, 0.10, "DirtRoad", 0.26, 0.10,
         "DirtRoad", 0.20, 0.10, "DirtRoad", 0.22, 0.10],
        # Frame 2: brake only (2), Grass
        [33, 0.0, 0.0, 0.85, 0.0, 0.0, 24.0, 24.0, 0.55, 0.22, 2, 6000.0, 2,
         0.0, 1.0, 0.0, 0.0, 0.0, 1.0,
         "Grass", 0.45, 0.14, "Grass", 0.45, 0.14,
         "Grass", 0.40, 0.14, "Grass", 0.40, 0.14],
        # Frame 3: coast (0), Air (all 4 wheels airborne)
        [100, 0.0, 1.2, 2.50, 0.0, 0.5, 24.0, 24.0, 0.0, 0.0, 0, 5200.0, 2,
         0.0, 1.0, 0.0, 0.0, 0.0, 1.0,
         "Air", 0.0, 0.25, "Air", 0.0, 0.25,
         "Air", 0.0, 0.25, "Air", 0.0, 0.25],
    ]
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(rows)


def test_load_openplanet_jsonl_normalizes_events_and_surfaces(tmp_path: Path) -> None:
    jsonl_path = tmp_path / "openplanet_run.jsonl"
    n_frames = _write_openplanet_jsonl(
        jsonl_path, run_id="op_run_1", map_uid="UID_SPRING_01", overbrake=True
    )

    ctx, obs = load_openplanet_jsonl(jsonl_path)
    assert ctx.game == "trackmania_2020"
    assert ctx.map_or_seed == "UID_SPRING_01"
    assert ctx.mod_state == "openplanet"
    assert len(obs) == n_frames
    assert obs[0].provenance.source == DataSource.GAME_TELEMETRY
    assert obs[0].t_ms == 0
    assert any(o.extras["surface"] == "dirt" for o in obs)

    run = TrackmaniaAdapter().ingest_file(jsonl_path, player_id="op_player")
    ev_types = {e.event_type for e in run.events}
    assert "brake_pulse" in ev_types
    assert "surface_transition" in ev_types


def test_load_tmdojo_csv_23_fields_and_json_formats(tmp_path: Path) -> None:
    csv_path = tmp_path / "tmdojo_sample.csv"
    _write_tmdojo_csv(csv_path)

    ctx_csv, obs_csv = load_tmdojo_telemetry(
        csv_path,
        context_overrides={"map_or_seed": "UID_TMDOJO_01", "ruleset": "standard_no_tas"},
    )
    assert ctx_csv.map_or_seed == "UID_TMDOJO_01"
    assert len(obs_csv) == 4
    # gasAndBrake: 1=gas, 3=both, 2=brake, 0=neither
    assert obs_csv[0].inputs["throttle"] == 1.0 and obs_csv[0].inputs["brake"] == 0.0
    assert obs_csv[1].inputs["throttle"] == 1.0 and obs_csv[1].inputs["brake"] == 1.0
    assert obs_csv[2].inputs["throttle"] == 0.0 and obs_csv[2].inputs["brake"] == 1.0
    assert obs_csv[3].inputs["throttle"] == 0.0 and obs_csv[3].inputs["brake"] == 0.0
    assert obs_csv[1].extras["surface"] == "dirt"
    assert obs_csv[2].extras["surface"] == "grass"
    assert obs_csv[3].extras["ground_contact"] is False
    assert abs(float(obs_csv[1].extras["mean_slip"]) - 0.23) < 1e-6

    json_path = tmp_path / "tmdojo_sample.json"
    json_payload = {
        "map_uid": "UID_TMDOJO_01",
        "map_name": "TMDojo Test Map",
        "run_id": "tmd_json_1",
        "samples": [
            {
                "currentRaceTime": 0,
                "position": {"x": 0.0, "y": 0.0, "z": 0.0},
                "velocity": {"x": 0.0, "y": 0.0, "z": 25.0},
                "speed": 25.0,
                "inputSteer": 0.0,
                "gasAndBrake": 1,
                "engineCurGear": 2,
                "fLGroundContactMaterial": "Asphalt",
                "fLSlipCoef": 0.02,
            },
            {
                "currentRaceTime": 20,
                "position": {"x": 0.0, "y": 0.0, "z": 0.5},
                "velocity": {"x": 0.0, "y": 0.0, "z": 26.0},
                "speed": 26.0,
                "inputSteer": -0.2,
                "gasAndBrake": 2,
                "engineCurGear": 2,
                "fLGroundContactMaterial": "Ice",
                "fLSlipCoef": 0.30,
            },
        ],
    }
    json_path.write_text(json.dumps(json_payload), encoding="utf-8")
    ctx_json, obs_json = load_tmdojo_telemetry(json_path)
    assert ctx_json.map_or_seed == "UID_TMDOJO_01"
    assert obs_json[1].extras["surface"] == "ice"
    assert obs_json[1].inputs["brake"] == 1.0


def test_load_tmtas_exchange_json_isolates_tas_ruleset_and_policy(tmp_path: Path) -> None:
    tas_path = tmp_path / "tmtas_replay.json"
    tas_payload = {
        "source": "tmtas.exchange",
        "origin_url": "https://tmtas.exchange/api/replays?track_id=42",
        "license_name": "tmtas_public_benchmark",
        "track_id": 42,
        "map_uid": "UID_SHARED_01",
        "is_tas": True,
        "samples": [
            {
                "currentRaceTime": 0,
                "position": [0, 0, 0],
                "velocity": [0, 0, 30],
                "gasAndBrake": 1,
            },
            {
                "currentRaceTime": 17,
                "position": [0, 0, 0.51],
                "velocity": [0, 0, 31],
                "gasAndBrake": 1,
            },
        ],
    }
    tas_path.write_text(json.dumps(tas_payload), encoding="utf-8")

    ctx_tas, obs_tas = load_tmdojo_telemetry(tas_path, is_reference=True)
    assert ctx_tas.ruleset == "tas"
    assert ctx_tas.public_policy is not None
    assert ctx_tas.public_policy.ml_training_allowed is False
    assert obs_tas[0].provenance.source == DataSource.PUBLIC_API

    human_ctx = ctx_tas.model_copy(update={"ruleset": "standard_no_tas", "is_reference": False})
    assert ctx_tas.comparability_key() != human_ctx.comparability_key()


def test_ingest_pipeline_analyzes_openplanet_against_tmdojo_reference(tmp_path: Path) -> None:
    ref_frames = _simulate_openplanet_frames(overbrake=False)
    tmdojo_samples = [
        {
            "currentRaceTime": f["t_ms"],
            "position": f["pos"],
            "velocity": f["vel"],
            "speed": f["speed_ms"],
            "inputSteer": f["steer"],
            "gasAndBrake": (1 if float(f["throttle"]) > 0.5 else 0)  # type: ignore[arg-type]
            | (2 if float(f["brake"]) > 0.5 else 0),  # type: ignore[arg-type]
            "engineCurGear": f["gear"],
            "fLGroundContactMaterial": f["fl_surface"],
            "fLSlipCoef": f["fl_slip"],
        }
        for f in ref_frames
    ]
    ref_path = tmp_path / "ref_tmdojo.json"
    ref_path.write_text(
        json.dumps(
            {
                "run_id": "ref_tmd_01",
                "map_uid": "UID_PIPE_01",
                "ruleset": "standard_no_tas",
                "completed": True,
                "finish_time_ms": ref_frames[-1]["t_ms"],
                "samples": tmdojo_samples,
            }
        ),
        encoding="utf-8",
    )
    player_path = tmp_path / "player_openplanet.jsonl"
    _write_openplanet_jsonl(
        player_path, run_id="player_op_01", map_uid="UID_PIPE_01", overbrake=True
    )

    store = LocalRunStore(tmp_path / "store")
    ref_run = ingest_run(store, ref_path, player_id="pro_tmd", is_reference=True)
    player_run = ingest_run(store, player_path, player_id="local_op", is_reference=False)

    assert ref_run.context.comparability_key() == player_run.context.comparability_key()
    report, hyps = analyze_run_against_references(
        store,
        player_run_id=player_run.run_id,
        reference_run_ids=[ref_run.run_id],
    )
    assert report.total_deficit_ms > 150.0
    assert len(report.attributions) >= 1
    assert len(hyps) >= 1
    assert "Most supported explanation" in report.summary_markdown


def test_ingest_edge_cases_negative_surface_bare_list_and_openplanet_json(tmp_path: Path) -> None:
    assert _normalize_surface("-2") == ("air", False)

    bare_list_path = tmp_path / "bare.json"
    bare_list_path.write_text(
        json.dumps(
            [
                {
                    "map_uid": "UID_BARE_01",
                    "run_id": "bare_run_1",
                    "currentRaceTime": 0,
                    "position": [0, 0, 0],
                    "velocity": [0, 0, 20],
                    "gasAndBrake": 1,
                },
                {
                    "currentRaceTime": 17,
                    "position": [0, 0, 0.34],
                    "velocity": [0, 0, 21],
                    "gasAndBrake": 1,
                },
            ]
        ),
        encoding="utf-8",
    )
    ctx_bare, obs_bare = load_tmdojo_telemetry(bare_list_path)
    assert ctx_bare.map_or_seed == "UID_BARE_01"
    assert len(obs_bare) == 2

    op_json_path = tmp_path / "op_wrapped.json"
    op_json_path.write_text(
        json.dumps(
            {
                "source": "openplanet",
                "map_uid": "UID_OP_JSON",
                "run_id": "op_json_1",
                "frames": _simulate_openplanet_frames(overbrake=False)[:10],
            }
        ),
        encoding="utf-8",
    )
    ctx_op, obs_op = load_telemetry_file(op_json_path)
    assert ctx_op.mod_state == "openplanet"
    assert ctx_op.map_or_seed == "UID_OP_JSON"
    assert len(obs_op) == 10
