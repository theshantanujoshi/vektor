"""Unit tests for Openplanet DataSender v2.0 TCP bridge and Win32 HUD formatting."""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path

from vektor.adapters.trackmania.synthetic import generate_synthetic_suite
from vektor.core.schema import HypothesisStatus
from vektor.overlay import (
    DataSenderConfig,
    DataSenderSession,
    OverlayPrefsStore,
    Win32OverlayHud,
    format_hud_state,
    surface_name_from_id,
)
from vektor.pipeline import analyze_run_against_references, ingest_run
from vektor.storage.store import LocalRunStore


def _synthetic_vstate_msg(
    obs,
    *,
    t_wall_ms: int,
    race_start_time: int = 1000,
    finished: bool = False,
) -> dict:
    fl_mat = 8 if obs.extras.get("surface") == "dirt" else 16
    fr_mat = 8 if obs.extras.get("surface") == "dirt" else 16
    return {
        "type": "snapshot",
        "source": "vehicle_state",
        "t": t_wall_ms,
        "seq": obs.seq + 1,
        "data": {
            "available": True,
            "t": t_wall_ms,
            "pos": [obs.pos.x, obs.pos.y, obs.pos.z],
            "worldVel": [obs.vel.x, obs.vel.y, obs.vel.z],
            "dir": [0.0, 0.0, 1.0],
            "up": [0.0, 1.0, 0.0],
            "spd": obs.speed_ms,
            "steer": float(obs.inputs.get("steer", 0.0)),
            "throttle": float(obs.inputs.get("throttle", 0.0)),
            "brake": float(obs.inputs.get("brake", 0.0)),
            "gear": 3,
            "rpm": 7200.0,
            "FL": {"slip": 0.02, "mat": fl_mat},
            "FR": {"slip": 0.02, "mat": fr_mat},
            "RL": {"slip": 0.01, "mat": 16},
            "RR": {"slip": 0.01, "mat": 16},
            "groundContact": True,
            "finished": finished,
            "vehicleState": {"engine": {"raceStartTime": race_start_time}},
        },
    }


def test_surface_id_mapping_handles_air_null_and_surfaces() -> None:
    assert surface_name_from_id(-1) == "Air"
    assert surface_name_from_id(80) == "Air"  # XXX_Null
    assert surface_name_from_id(16) == "Asphalt"
    assert surface_name_from_id(8) == "DirtRoad"
    assert surface_name_from_id(2) == "Grass"
    assert surface_name_from_id(74) == "Ice"
    assert surface_name_from_id(77) == "Plastic"


def test_track_change_clears_previous_name_timing_and_hud(tmp_path: Path) -> None:
    from vektor.overlay.models import OverlayFrameState

    store = LocalRunStore(tmp_path / "store")
    session = DataSenderSession(store, OverlayPrefsStore(store.base_dir))
    session.set_connected(True)
    session.handle_message(
        {"type": "snapshot", "source": "race_data", "data": {"available": True, "map": "track-one"}}
    )
    session._map_name = "First track"
    session._ml_race_time_ms = 21966
    session._ml_is_finished = True
    session._latest = replace(
        session.latest_snapshot,
        has_vehicle=True,
        t_ms=21966,
        frame=OverlayFrameState(t_ms=21966, mode="racing", s_m=100, speed_kmh=120),
    )
    changed = session.handle_message(
        {"type": "snapshot", "source": "race_data", "data": {"available": True, "map": "track-two"}}
    )
    assert changed.map_uid == "track-two"
    assert changed.map_name != "First track"
    assert changed.frame is None
    assert changed.t_ms is None
    assert session._ml_race_time_ms is None
    assert session._ml_is_finished is False


def test_datasender_session_streams_into_mirror_writes_jsonl_and_preserves_hypotheses(
    tmp_path: Path,
) -> None:
    store = LocalRunStore(tmp_path / "store")
    prefs = OverlayPrefsStore(store.base_dir)
    capture_dir = tmp_path / "op_runs"
    suite = generate_synthetic_suite()
    base = suite["baseline_runs"][-1]
    comp = suite["complied_runs"][0]
    for r in [*suite["refs"], base]:
        store.save_run(r)
    _, hyps = analyze_run_against_references(store, player_run_id=base.run_id)
    assert all(h.status == HypothesisStatus.PROPOSED for h in hyps)

    clock_now = [100.0]
    cfg = DataSenderConfig(
        auto_capture=True,
        capture_dir=capture_dir,
        post_finish_cooldown_s=2.5,
    )
    session = DataSenderSession(store, prefs, config=cfg, clock=lambda: clock_now[0])
    session.set_connected(True)

    # Race data announces map UID cleanly (outside driving loop).
    snap = session.handle_message(
        {
            "type": "snapshot",
            "source": "race_data",
            "data": {"available": True, "map": "tm_synth_circuit_01"},
        }
    )
    assert snap.brief_status == "ready"
    assert snap.map_uid == "tm_synth_circuit_01"

    # Simulate countdown frame (< 0) followed by live complied lap frames.
    session.handle_message(
        {
            "type": "snapshot",
            "source": "player_cp_info",
            "data": {
                "available": True,
                "localPlayer": {
                    "isLocalPlayer": True,
                    "currentRaceTime": -900,
                    "isFinished": False,
                    "requestsSpectate": False,
                },
            },
        }
    )
    pre = session.handle_message(_synthetic_vstate_msg(comp.observations[0], t_wall_ms=5000))
    assert pre.frame is not None
    assert pre.frame.mode == "prestart"
    lines_pre = format_hud_state(pre)
    assert lines_pre.visible is True
    assert lines_pre.cue_title is not None
    assert pre.frame.active_cue is not None
    legacy_cue = pre.frame.active_cue.model_copy(
        update={"short_drill": "Carry speed through seg_02_corner_left"}
    )
    legacy_lines = format_hud_state(
        replace(pre, frame=pre.frame.model_copy(update={"active_cue": legacy_cue}))
    )
    assert legacy_lines.cue_body == "Carry speed through Segment 2 · left corner"

    flashes_seen = []
    last_idx = len(comp.observations) - 1
    for i, ob in enumerate(comp.observations):
        clock_now[0] = 100.0 + ob.t_ms / 1000.0
        session.handle_message(
            {
                "type": "snapshot",
                "source": "player_cp_info",
                "data": {
                    "available": True,
                    "localPlayer": {
                        "isLocalPlayer": True,
                        "currentRaceTime": ob.t_ms,
                        "isFinished": i == last_idx,
                        "startTime": 2000,
                        "finishTime": ob.t_ms if i == last_idx else 2147483647,
                        "requestsSpectate": False,
                    },
                },
            }
        )
        out = session.handle_message(
            _synthetic_vstate_msg(
                ob,
                t_wall_ms=6000 + ob.t_ms,
                race_start_time=2000,
                finished=(i == last_idx),
            )
        )
        if out.frame and out.frame.flash:
            flashes_seen.append(out.frame.flash)

    assert any(fl.verdict == "passed" for fl in flashes_seen)
    assert out.last_saved_capture is not None
    saved_path = Path(out.last_saved_capture)
    assert saved_path.is_file()
    assert saved_path.suffix == ".jsonl"

    # Verify post-finish HUD line state & M1 ingest parity on recorded DataSender JSONL.
    ingest_store = LocalRunStore(tmp_path / "reingest")
    ingested = ingest_run(ingest_store, saved_path)
    assert ingested.context.map_or_seed == "tm_synth_circuit_01"
    assert ingested.outcome.completed is True
    assert ingested.outcome.total_time_ms == comp.observations[-1].t_ms
    assert len(ingested.observations) == len(comp.observations) - 1  # final frame was finished=True
    raw_lines = saved_path.read_text(encoding="utf-8").splitlines()
    assert json.loads(raw_lines[0])["type"] == "metadata"
    sample_row = json.loads(raw_lines[1])
    assert sample_row["fl_slip"] == 0.02
    assert sample_row["fl_surface"] in ("Asphalt", "DirtRoad")

    # Hypotheses in analytical store remain PROPOSED (no auto-verification).
    for h in store.list_hypotheses():
        assert h.status == HypothesisStatus.PROPOSED
        assert h.followup_run_ids == []


def test_hud_labels_hide_internal_ids_and_prioritize_lap_time() -> None:
    from vektor.overlay.datasender import LiveHudSnapshot
    from vektor.overlay.models import OverlayFrameState

    uid = "kFAkAeGS10_LZqazKRtwTClKAWa"
    snap = LiveHudSnapshot(
        connected=True,
        has_vehicle=True,
        map_uid=uid,
        map_name=uid,
        t_ms=21966,
        speed_kmh=182.4,
        recording_samples=1095,
    )
    lines = format_hud_state(snap)
    assert lines.header.startswith("Unnamed track")
    assert uid not in lines.header
    assert lines.primary_value == "21.966 s"
    assert lines.speed_value == "182 km/h"
    assert "1095" not in lines.comparison_label
    assert not lines.has_reference
    compared = format_hud_state(
        LiveHudSnapshot(
            connected=True,
            has_vehicle=True,
            map_name="$f00Test Circuit",
            matched_line_id="line_01",
            speed_kmh=182.4,
            frame=OverlayFrameState(
                t_ms=21966, mode="racing", s_m=200, speed_kmh=182.4, delta_ms=-230
            ),
        )
    )
    assert compared.header == "Test Circuit"
    assert compared.primary_value == "-0.230 s"
    assert compared.has_reference
    assert "line_01" not in compared.header


def test_win32_hud_window_lifecycle_and_unavailable_fallback(tmp_path: Path) -> None:
    store = LocalRunStore(tmp_path / "store")
    prefs = OverlayPrefsStore(store.base_dir)
    session = DataSenderSession(store, prefs, config=DataSenderConfig(auto_capture=False))
    session.set_connected(True)

    # Absent MLFeed + no viewing player -> clean hidden HUD state.
    session.handle_message(
        {
            "type": "snapshot",
            "source": "race_data",
            "data": {"available": False, "reason": "mlfeed_race_data_dependency_unavailable"},
        }
    )
    idle = session.handle_message(
        {
            "type": "snapshot",
            "source": "vehicle_state",
            "data": {"available": False, "reason": "no_viewing_player_state"},
        }
    )
    assert idle.mlfeed_available is False
    assert format_hud_state(idle).visible is False

    if sys.platform == "win32":
        import time as _time

        from vektor.overlay.datasender import LiveHudSnapshot

        hud = Win32OverlayHud()
        hud.start()
        hud.update(idle)
        hud.update(
            LiveHudSnapshot(
                connected=True,
                has_vehicle=True,
                map_uid="tm_synth_circuit_01",
                brief_status="ready",
                speed_kmh=142.0,
                t_ms=1200,
            )
        )
        _time.sleep(0.05)
        hud.close()


def test_datasender_discards_incomplete_restarts_and_reloads_on_wal_change(
    tmp_path: Path,
) -> None:
    store = LocalRunStore(tmp_path / "store")
    prefs = OverlayPrefsStore(store.base_dir)
    capture_dir = tmp_path / "op_runs"
    suite = generate_synthetic_suite()
    base = suite["baseline_runs"][-1]
    for r in suite["refs"]:
        store.save_run(r)

    clock_now = [200.0]
    cfg = DataSenderConfig(auto_capture=True, capture_dir=capture_dir)
    session = DataSenderSession(store, prefs, config=cfg, clock=lambda: clock_now[0])
    session.set_connected(True)
    session.handle_message(
        {
            "type": "snapshot",
            "source": "race_data",
            "data": {"available": True, "map": "tm_synth_circuit_01"},
        }
    )

    # Incomplete attempt restarted mid-lap (finished=False) must NOT save a fake .jsonl.
    session.handle_message(
        {
            "type": "snapshot",
            "source": "race_data",
            "t": 1000,
            "data": {"available": True, "map": "tm_synth_circuit_01", "gameTime": 500},
        }
    )
    for i in range(4):
        obs = base.observations[i]
        session.handle_message(
            _synthetic_vstate_msg(obs, t_wall_ms=1000 + i * 20, race_start_time=500, finished=False)
        )
    assert session.latest_snapshot.recording_samples == 4
    # Player hits Restart mid-lap -> new raceStartTime cleanly discards old .jsonl.part.
    session.handle_message(
        _synthetic_vstate_msg(
            base.observations[0], t_wall_ms=1200, race_start_time=600, finished=False
        )
    )
    session.close()
    saved_files = list((capture_dir / "tm_synth_circuit_01").glob("*.jsonl"))
    assert saved_files == []

    # Simulate SQLite WAL commit (vektor.db-wal updated while vektor.db mtime stays unchanged).
    store.save_run(base)
    analyze_run_against_references(store, player_run_id=base.run_id)
    wal_path = store.db_path.with_name(f"{store.db_path.name}-wal")
    wal_path.write_bytes(b"simulated wal write")
    clock_now[0] = 205.0
    session.set_connected(True)
    session.handle_message(
        {
            "type": "snapshot",
            "source": "vehicle_state",
            "data": {"available": False, "reason": "no_viewing_player_state"},
        }
    )
    assert session.latest_snapshot.brief_status == "ready"
    assert session.latest_snapshot.matched_line_id is not None
    # Verify compiled brief now carries cues reloaded via WAL token check.
    assert session._brief is not None and len(session._brief.cues) > 0
