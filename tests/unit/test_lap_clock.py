from pathlib import Path

from vektor.overlay.datasender import DataSenderConfig, DataSenderSession
from vektor.overlay.hud_window import format_hud_state
from vektor.overlay.prefs import OverlayPrefsStore
from vektor.storage.store import LocalRunStore


def make_session(tmp_path: Path):
    store = LocalRunStore(tmp_path / "library")
    clock = [100.0]
    session = DataSenderSession(
        store,
        OverlayPrefsStore(store.base_dir),
        config=DataSenderConfig(capture_dir=tmp_path / "captures", map_uid_fallback="track"),
        clock=lambda: clock[0],
    )
    session.set_connected(True)
    return session, clock


def vehicle(session, wall: int, start: int):
    return session.handle_message(
        {
            "type": "snapshot",
            "source": "vehicle_state",
            "t": wall,
            "data": {"available": True, "t": wall, "spd": 0, "engine": {"raceStartTime": start}},
        }
    )


def feed(session, wall: int, game: int, player=None, source="player_cp_info"):
    data = {"available": True, "map": "track", "gameTime": game}
    if player is not None:
        data["localPlayer"] = player
    return session.handle_message({"type": "snapshot", "source": source, "t": wall, "data": data})


def test_invalid_start_marker_cannot_reuse_previous_lap_time(tmp_path: Path) -> None:
    session, _ = make_session(tmp_path)
    feed(
        session,
        1000,
        17000,
        {"startTime": 10000, "currentRaceTime": 7000, "isSpawned": True, "playerIsRacing": True},
    )
    assert vehicle(session, 1000, 10000).t_ms == 7000
    # Captured live: engine invalidates the start before the next CP snapshot arrives.
    reset = vehicle(session, 1020, 4294967295)
    assert reset.t_ms < 0
    assert reset.recording_samples == 0
    assert format_hud_state(reset).primary_value == "Ready"
    session.close()


def test_game_clock_countdown_then_zero_start_does_not_count_vehicle_spawn(tmp_path: Path) -> None:
    session, _ = make_session(tmp_path)
    feed(session, 5000, 9000, source="race_data")
    countdown = vehicle(session, 5000, 10000)
    assert countdown.t_ms == -1000
    assert countdown.recording_samples == 0
    feed(session, 5800, 9800, source="race_data")
    assert vehicle(session, 5800, 10000).t_ms == -200
    feed(session, 6000, 10000, source="race_data")
    assert vehicle(session, 6000, 10000).t_ms == 0
    assert vehicle(session, 6016, 10000).t_ms == 16
    session.close()


def test_unknown_or_stale_timing_never_starts_a_wall_clock(tmp_path: Path) -> None:
    session, clock = make_session(tmp_path)
    assert vehicle(session, 1000, 10000).t_ms < 0
    assert vehicle(session, 2000, 10000).t_ms < 0
    feed(session, 2000, 9000, source="race_data")
    assert vehicle(session, 2000, 10000).t_ms < 0
    clock[0] += 2
    assert vehicle(session, 4000, 10000).t_ms < 0
    session.close()


def test_identity_only_race_data_cannot_freshen_old_player_clock(tmp_path: Path) -> None:
    session, clock = make_session(tmp_path)
    feed(session, 1000, 17000, {"startTime": 10000, "currentRaceTime": 7000})
    assert vehicle(session, 1000, 10000).t_ms == 7000
    clock[0] += 2
    session.handle_message(
        {
            "type": "snapshot",
            "source": "race_data",
            "data": {"available": True, "map": "track", "localPlayer": {"name": "Player"}},
        }
    )
    assert vehicle(session, 3000, 10000).t_ms < 0
    session.close()


def test_late_player_snapshot_from_previous_lap_cannot_seed_new_start(tmp_path: Path) -> None:
    session, _ = make_session(tmp_path)
    feed(session, 1000, 17000, {"startTime": 10000, "currentRaceTime": 7000})
    assert vehicle(session, 1000, 10000).t_ms == 7000
    # New engine start is in the future; player state is still for the old attempt.
    assert vehicle(session, 1020, 18500).t_ms == -1480
    session.close()


def test_engine_start_zero_and_missing_game_clock_stay_ready(tmp_path: Path) -> None:
    session, _ = make_session(tmp_path)
    feed(
        session,
        1000,
        17000,
        {"startTime": 0, "currentRaceTime": 17000, "isSpawned": False, "playerIsRacing": False},
    )
    assert vehicle(session, 1000, 0).t_ms < 0
    assert vehicle(session, 1000, -1).t_ms < 0
    session.close()
