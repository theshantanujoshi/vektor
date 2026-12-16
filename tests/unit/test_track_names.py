"""Track-name recovery and map changes preserve exact recording identities."""

from __future__ import annotations

import json
import struct
from pathlib import Path

from vektor.adapters.trackmania.map_names import LocalMapNames, map_display_name
from vektor.overlay.datasender import DataSenderConfig, DataSenderSession
from vektor.overlay.prefs import OverlayPrefsStore
from vektor.pipeline import ingest_run
from vektor.storage.store import LocalRunStore
from vektor.web.projections import ProjectionService


def _header(path: Path, uid: str, name: str) -> None:
    path.write_bytes(
        b"GBX"
        + struct.pack("<H", 6)
        + b"BUCR"
        + struct.pack("<I", 0x03093000)
        + f'<header><map uid="{uid}" name="{name}" /></header>'.encode()
    )


def test_local_headers_resolve_names_by_exact_uid_and_ignore_bad_files(tmp_path: Path) -> None:
    _header(tmp_path / "one.Replay.Gbx", "TrackOne", "$f00First circuit")
    _header(tmp_path / "two.Map.Gbx", "TrackTwo", "Second circuit")
    (tmp_path / "broken.gbx").write_bytes(b"not a GBX")
    names = LocalMapNames([tmp_path])
    assert names.resolve("TrackOne", "TrackOne") == "First circuit"
    assert names.resolve("TrackTwo") == "Second circuit"
    assert names.resolve("trackone") is None
    assert names.resolve("absent") is None
    assert names.resolve("provided", "Named by the game") == "Named by the game"
    assert map_display_name(None, "TrackOne") != map_display_name(None, "trackone")


def test_gbx_name_lookup_reads_only_header_bytes(tmp_path: Path, monkeypatch) -> None:
    from vektor.adapters.trackmania.public_refs import inspect_gbx_header

    path = tmp_path / "map.gbx"
    _header(path, "TrackOne", "First circuit")

    def reject_full_read(self):
        raise AssertionError("Name lookup must not load a complete replay")

    monkeypatch.setattr(Path, "read_bytes", reject_full_read)
    assert inspect_gbx_header(path, header_only=True).map_name == "First circuit"


def test_consecutive_tracks_with_same_timer_have_separate_named_captures(tmp_path: Path) -> None:
    _header(tmp_path / "one.gbx", "TrackOne", "First circuit")
    _header(tmp_path / "two.gbx", "TrackTwo", "Second circuit")
    names = LocalMapNames([tmp_path])
    store = LocalRunStore(tmp_path / "library")
    session = DataSenderSession(
        store,
        OverlayPrefsStore(store.base_dir),
        map_names=names,
        config=DataSenderConfig(capture_dir=tmp_path / "captures"),
    )
    session.set_connected(True)
    for uid in ("TrackOne", "TrackTwo"):
        # Both supported race sources carry map identity.
        session.handle_message(
            {
                "type": "snapshot",
                "source": "player_cp_info",
                "t": 1000,
                "data": {"available": True, "map": uid, "gameTime": 100},
            }
        )
        for i in range(4):
            session.handle_message(
                {
                    "type": "snapshot",
                    "source": "vehicle_state",
                    "data": {
                        "available": True,
                        "t": 1000 + i * 20,
                        "spd": 20,
                        "pos": [0, 0, i],
                        "worldVel": [0, 0, 20],
                        "finished": i == 3,
                        "vehicleState": {"engine": {"raceStartTime": 100}},
                    },
                }
            )
    session.close()
    captures = sorted((tmp_path / "captures").rglob("*.jsonl"))
    assert len(captures) == 2
    metadata = [json.loads(path.read_text().splitlines()[0]) for path in captures]
    assert {row["map_uid"]: row["map_name"] for row in metadata} == {
        "TrackOne": "First circuit",
        "TrackTwo": "Second circuit",
    }
    for path in captures:
        ingest_run(store, path)
    groups = ProjectionService(store).list_runs_grouped().comparability_groups
    assert len(groups) == 2
    assert len({group.comparability_key for group in groups}) == 2


def test_legacy_uid_named_recordings_get_readable_projection_without_rewriting(
    tmp_path: Path,
) -> None:
    _header(tmp_path / "one.gbx", "TrackOne", "First circuit")
    capture = tmp_path / "legacy.jsonl"
    capture.write_text(
        "\n".join(
            json.dumps(row)
            for row in [
                {
                    "type": "metadata",
                    "run_id": "legacy",
                    "map_uid": "TrackOne",
                    "map_name": "TrackOne",
                },
                {"t_ms": 0, "pos": [0, 0, 0], "vel": [0, 0, 20], "speed_ms": 20},
                {"t_ms": 20, "pos": [0, 0, 1], "vel": [0, 0, 20], "speed_ms": 20},
            ]
        )
        + "\n"
    )
    store = LocalRunStore(tmp_path / "library")
    run = ingest_run(store, capture)
    projections = ProjectionService(store)
    projections._map_names = LocalMapNames([tmp_path])
    result = projections.list_runs_grouped()
    assert result.runs[0].map_name == "First circuit"
    assert result.comparability_groups[0].map_name == "First circuit"
    assert store.load_run(run.run_id).context.map_name == "TrackOne"
