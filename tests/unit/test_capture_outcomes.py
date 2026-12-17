"""Finish evidence survives capture and import without inventing sample timestamps."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from vektor.adapters.trackmania.adapter import TrackmaniaAdapter
from vektor.overlay import DataSenderConfig, DataSenderSession, OverlayPrefsStore
from vektor.storage.store import LocalRunStore


def _session(tmp_path: Path) -> DataSenderSession:
    store = LocalRunStore(tmp_path / "store")
    return DataSenderSession(
        store,
        OverlayPrefsStore(store.base_dir),
        config=DataSenderConfig(auto_capture=True, capture_dir=tmp_path / "captures"),
        clock=lambda: 100.0,
    )


def test_countdown_samples_cannot_be_imported_as_a_finished_lap(tmp_path):
    path = tmp_path / "countdown.jsonl"
    rows = [{"type": "metadata", "map_uid": "UID", "completed": True}]
    rows.extend(
        {"t_ms": t, "pos": [0, 0, i], "vel": [0, 0, 0]} for i, t in enumerate((-2000, -1000, 0))
    )
    path.write_text("\n".join(json.dumps(row) for row in rows))
    with pytest.raises(ValueError, match="2.*nonnegative"):
        TrackmaniaAdapter().ingest_file(path, player_id="player")


def _feed(
    session: DataSenderSession,
    time_ms: int,
    *,
    finish_time: int | None = None,
    finished: bool = False,
    start: int = 10000,
) -> None:
    player = {"currentRaceTime": time_ms, "startTime": start, "isFinished": finished}
    if finish_time is not None:
        player["finishTime"] = finish_time
    session.handle_message(
        {
            "type": "snapshot",
            "source": "player_cp_info",
            "data": {
                "available": True,
                "map": "test-map",
                "localPlayer": player,
            },
        }
    )
    session.handle_message(
        {
            "type": "snapshot",
            "source": "vehicle_state",
            "data": {
                "available": True,
                "t": 50000 + time_ms,
                "pos": [0, 0, time_ms / 1000],
                "worldVel": [0, 0, 1],
                "spd": 1,
                "finished": finished,
                "vehicleState": {"engine": {"raceStartTime": start}},
            },
        }
    )


def test_official_finish_survives_datasender_ingest_roundtrip(tmp_path: Path) -> None:
    session = _session(tmp_path)
    for stamp in (25, 500, 980):
        _feed(session, stamp)
    # The frame clock keeps ticking after the official finish.
    _feed(session, 1300, finished=True, finish_time=1000)
    path = Path(session.latest_snapshot.last_saved_capture)
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert rows[-1] == {"type": "metadata", "completed": True, "finish_time_ms": 1000}
    run = TrackmaniaAdapter().ingest_file(path, player_id="player")
    assert run.outcome.total_time_ms == 1000
    assert run.outcome.completed is True
    assert [o.t_ms for o in run.observations] == [25, 500, 980]


@pytest.mark.parametrize(
    "metadata,last_row,completed,total",
    [
        ({"completed": False}, {}, False, 955),
        ({}, {}, False, 955),
        ({"completed": True, "finish_time_ms": 1000}, {}, True, 1000),
        ({"completed": False, "finish_time_ms": 1000}, {"completed": True}, False, 955),
        ({}, {"completed": False}, False, 955),
        ({}, {"completed": True, "finish_time_ms": 1000}, True, 1000),
        ({"completed": True, "finish_time_ms": 0}, {}, True, 0),
        ({"finish_time_ms": 0}, {}, False, 955),
        ({"completed": True, "finish_time_ms": 2147483647}, {}, True, 955),
    ],
)
def test_import_requires_finish_evidence(tmp_path, metadata, last_row, completed, total):
    path = tmp_path / "capture.jsonl"
    rows = [
        {"type": "metadata", "map_uid": "map", **metadata},
        {"t_ms": 25, "pos": [0, 0, 0]},
        {"t_ms": 980, "pos": [0, 0, 1], **last_row},
    ]
    path.write_text("\n".join(json.dumps(row) for row in rows))
    run = TrackmaniaAdapter().ingest_file(path, player_id="player")
    assert run.outcome.completed is completed
    assert run.outcome.valid_run is completed
    assert run.outcome.total_time_ms == total
    assert [o.t_ms for o in run.observations] == [25, 980]


def test_exported_tmdojo_preserves_explicit_dnf(tmp_path: Path) -> None:
    path = tmp_path / "export.json"
    path.write_text(
        json.dumps(
            {
                "completed": False,
                "samples": [
                    {"t_ms": 3000, "pos": [0, 0, 0]},
                    {"t_ms": 3500, "pos": [0, 0, 1]},
                ],
            }
        )
    )
    run = TrackmaniaAdapter().ingest_file(path, player_id="player")
    assert run.outcome.completed is False
    assert run.outcome.valid_run is False
    assert [o.t_ms for o in run.observations] == [3000, 3500]


def test_finished_flag_without_official_time_does_not_fabricate_one(tmp_path: Path) -> None:
    session = _session(tmp_path)
    _feed(session, 25)
    _feed(session, 980)
    _feed(session, 1300, finished=True)
    session.close()
    path = next((tmp_path / "captures" / "test-map").glob("*.jsonl"))
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert rows[-1] == {"type": "metadata", "completed": True}
    run = TrackmaniaAdapter().ingest_file(path, player_id="player")
    assert run.outcome.total_time_ms == 955
    assert run.outcome.completed is True


def test_new_attempt_does_not_reuse_previous_official_finish(tmp_path: Path) -> None:
    session = _session(tmp_path)
    _feed(session, 25)
    _feed(session, 980)
    _feed(session, 1300, finished=True, finish_time=1000)
    _feed(session, 30, start=20000)
    _feed(session, 900, start=20000)
    _feed(session, 1400, start=20000, finished=True)
    session.close()
    path = next((tmp_path / "captures" / "test-map").glob("*.jsonl"))
    run = TrackmaniaAdapter().ingest_file(path, player_id="player")
    assert "finish_time_ms" not in run.observations[-1].extras
    assert run.outcome.total_time_ms == 870


@pytest.mark.parametrize("finish_time,total", [(0, 0), (2147483647, 955), (-1, 955)])
def test_datasender_finish_zero_and_invalid_result_sentinels(tmp_path, finish_time, total):
    session = _session(tmp_path)
    _feed(session, 25)
    _feed(session, 980)
    _feed(session, 1300, finished=True, finish_time=finish_time)
    session.close()
    path = next((tmp_path / "captures" / "test-map").glob("*.jsonl"))
    run = TrackmaniaAdapter().ingest_file(path, player_id="player")
    assert run.outcome.total_time_ms == total


def test_exported_openplanet_container_preserves_official_result(tmp_path: Path) -> None:
    path = tmp_path / "export.json"
    path.write_text(
        json.dumps(
            {
                "source": "openplanet",
                "completed": True,
                "finish_time_ms": 4000,
                "frames": [
                    {"t_ms": 3000, "pos": [0, 0, 0]},
                    {"t_ms": 3500, "pos": [0, 0, 1]},
                ],
            }
        )
    )
    run = TrackmaniaAdapter().ingest_file(path, player_id="player")
    assert run.outcome.total_time_ms == 4000
    assert run.outcome.completed is True
    assert [o.t_ms for o in run.observations] == [3000, 3500]


def test_late_previous_attempt_finish_cannot_complete_current_attempt(tmp_path: Path) -> None:
    session = _session(tmp_path)
    _feed(session, 25, start=20000)
    _feed(session, 500, start=20000)
    session.handle_message(
        {
            "type": "snapshot",
            "source": "player_cp_info",
            "data": {
                "available": True,
                "map": "test-map",
                "localPlayer": {
                    "startTime": 10000,
                    "currentRaceTime": 2000,
                    "isFinished": True,
                    "finishTime": 1000,
                },
            },
        }
    )
    # A fresh game clock establishes that the engine is racing a newer attempt.
    session.handle_message(
        {
            "type": "snapshot",
            "source": "race_data",
            "t": 50000,
            "data": {"available": True, "gameTime": 20550},
        }
    )
    snapshot = session.handle_message(
        {
            "type": "snapshot",
            "source": "vehicle_state",
            "data": {
                "available": True,
                "t": 50000,
                "pos": [0, 0, 1],
                "spd": 1,
                "vehicleState": {"engine": {"raceStartTime": 20000}},
            },
        }
    )
    assert snapshot.is_finished is False
    assert snapshot.last_saved_capture is None
    assert snapshot.recording_samples == 3
    session.close()


def test_vehicle_finish_waits_for_official_cp_snapshot_before_publication(tmp_path: Path) -> None:
    session = _session(tmp_path)
    _feed(session, 25)
    _feed(session, 980)
    session.handle_message(
        {
            "type": "snapshot",
            "source": "vehicle_state",
            "data": {
                "available": True,
                "t": 51300,
                "pos": [0, 0, 1.3],
                "spd": 1,
                "finished": True,
                "vehicleState": {"engine": {"raceStartTime": 10000}},
            },
        }
    )
    assert session.latest_snapshot.last_saved_capture is None
    # An older non-finished feed must not resume recording post-finish motion.
    _feed(session, 1400)
    snapshot = session.handle_message(
        {
            "type": "snapshot",
            "source": "player_cp_info",
            "data": {
                "available": True,
                "map": "test-map",
                "localPlayer": {
                    "startTime": 10000,
                    "currentRaceTime": 1350,
                    "isFinished": True,
                    "finishTime": 1000,
                },
            },
        }
    )
    run = TrackmaniaAdapter().ingest_file(Path(snapshot.last_saved_capture), player_id="player")
    assert run.outcome.total_time_ms == 1000
    assert [o.t_ms for o in run.observations] == [25, 980]
