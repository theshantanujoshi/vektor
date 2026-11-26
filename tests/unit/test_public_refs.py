"""Unit tests for M1-D public Trackmania reference client, licensing gate, and GBX inspector."""

from __future__ import annotations

import json
import struct
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from runlens.adapters.trackmania.public_refs import (
    TrackmaniaPublicClient,
    inspect_gbx_header,
)
from runlens.cli import app
from runlens.storage.store import LocalRunStore


def _build_synthetic_gbx(
    *,
    class_id: int = 0x03093000,
    map_uid: str = "UID_TMX_999",
    race_time_ms: int = 38420,
    author: str = "ProDriver",
    include_tm2020_ghost_chunk: bool = True,
) -> bytes:
    xml_header = (
        f'<header type="replay" exever="2026-01-15">'
        f'<map uid="{map_uid}" name="TMX Benchmark" author="Mapper" />'
        f'<desc author="{author}" />'
        f'<times best="{race_time_ms}" respawns="0" />'
        f"</header>"
    ).encode()
    # GBX v6 binary layout: magic "GBX", version uint16, format/ref/comp bytes, class_id uint32,
    # user_data_size uint32 + chunk count + xml header + optional 0x0309201D marker in body.
    buf = bytearray()
    buf.extend(b"GBX")
    buf.extend(struct.pack("<H", 6))
    buf.extend(b"BUCR")
    buf.extend(struct.pack("<I", class_id))
    user_data = struct.pack("<III", 1, 0x03093000, len(xml_header)) + xml_header
    buf.extend(struct.pack("<I", len(user_data)))
    buf.extend(user_data)
    if include_tm2020_ghost_chunk:
        buf.extend(struct.pack("<I", 0x0309201D))
    buf.extend(b"\x00" * 32)
    return bytes(buf)


def test_tmx_client_downloads_replay_and_persists_non_ml_policy(tmp_path: Path) -> None:
    gbx_bytes = _build_synthetic_gbx()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/maps/get_map_info/12345":
            return httpx.Response(
                200,
                json={
                    "TrackID": 12345,
                    "TrackUID": "UID_TMX_999",
                    "Name": "TMX Benchmark",
                    "AuthorReplayID": 67890,
                },
            )
        if request.url.path == "/replays/download/67890":
            return httpx.Response(200, content=gbx_bytes)
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    client = TrackmaniaPublicClient(transport=transport)
    store = LocalRunStore(tmp_path / "store")

    info = client.get_map_info(12345)
    assert info["TrackUID"] == "UID_TMX_999"

    artifact_path, policy = client.download_tmx_replay(
        67890, tmp_path / "downloads", store=store
    )
    assert artifact_path.exists()
    assert artifact_path.read_bytes() == gbx_bytes
    assert policy.ml_training_allowed is False
    assert policy.allowed_uses == ["benchmark_comparison"]

    persisted = store.list_public_sources()
    assert len(persisted) == 1
    assert persisted[0].ml_training_allowed is False
    assert "67890" in persisted[0].origin_url


def test_tmtas_client_fetches_replays_with_licensing_guard(tmp_path: Path) -> None:
    payload = [
        {
            "ReplayId": 501,
            "TrackId": 42,
            "MapUid": "UID_TAS_42",
            "RaceTimeMs": 29110,
            "Ruleset": "tas",
        }
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/replays" and request.url.params.get("track_id") == "42":
            return httpx.Response(200, json=payload)
        return httpx.Response(404)

    client = TrackmaniaPublicClient(transport=httpx.MockTransport(handler))
    store = LocalRunStore(tmp_path / "store")

    replays, policy = client.fetch_tmtas_replays(42, dest_dir=tmp_path / "tmtas", store=store)
    assert len(replays) == 1
    assert replays[0]["MapUid"] == "UID_TAS_42"
    assert policy.ml_training_allowed is False
    assert len(store.list_public_sources()) == 1
    tmtas_file = tmp_path / "tmtas" / "tmtas_track_42.json"
    saved_json = json.loads(tmtas_file.read_text(encoding="utf-8"))
    assert saved_json[0]["ReplayId"] == 501

    # Even when dest_dir is None, passing store must still persist the PublicSourcePolicy.
    store_only = LocalRunStore(tmp_path / "store_only")
    _, policy2 = client.fetch_tmtas_replays(42, store=store_only)
    assert policy2.ml_training_allowed is False
    assert len(store_only.list_public_sources()) == 1


def test_inspect_gbx_header_extracts_metadata_and_reports_tm2020_chunk(tmp_path: Path) -> None:
    gbx_path = tmp_path / "sample.Replay.Gbx"
    gbx_path.write_bytes(_build_synthetic_gbx())

    info = inspect_gbx_header(gbx_path)
    assert info.is_valid_gbx is True
    assert info.version == 6
    assert info.class_id == "0x03093000"
    assert info.map_uid == "UID_TMX_999"
    assert info.race_time_ms == 38420
    assert info.author == "ProDriver"
    assert info.game_version == "2026-01-15"
    assert info.has_tm2020_ghost_chunk is True
    assert info.telemetry_extraction_supported is False
    assert "Openplanet" in info.extraction_note

    bad_path = tmp_path / "not_gbx.bin"
    bad_path.write_bytes(b"NOT_GBX_DATA")
    with pytest.raises(ValueError, match="GBX"):
        inspect_gbx_header(bad_path)

    # Compressed TM2020 Replay.Gbx (body compression 'C', exever >= 2020) without raw 0x0309201D.
    comp_path = tmp_path / "compressed_tm2020.Replay.Gbx"
    comp_path.write_bytes(
        _build_synthetic_gbx(include_tm2020_ghost_chunk=False)
    )
    comp_info = inspect_gbx_header(comp_path)
    assert comp_info.has_tm2020_ghost_chunk is True
    assert comp_info.telemetry_extraction_supported is False


def test_cli_fetch_tmx_command_with_monkeypatched_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gbx_bytes = _build_synthetic_gbx(map_uid="UID_CLI_TMX")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/maps/get_map_info/777":
            return httpx.Response(
                200,
                json={
                    "TrackID": 777,
                    "TrackUID": "UID_CLI_TMX",
                    "Name": "CLI Map",
                    "AuthorReplayID": 888,
                },
            )
        if request.url.path == "/replays/download/888":
            return httpx.Response(200, content=gbx_bytes)
        return httpx.Response(404)

    monkeypatch.setattr(
        "runlens.cli.TrackmaniaPublicClient",
        lambda: TrackmaniaPublicClient(transport=httpx.MockTransport(handler)),
    )

    runner = CliRunner()
    data_dir = tmp_path / "data"
    result = runner.invoke(
        app,
        ["fetch-tmx", "777", "--data-dir", str(data_dir)],
    )
    assert result.exit_code == 0, result.output
    assert "UID_CLI_TMX" in result.output
    assert "ml_training_allowed=False" in result.output
    store = LocalRunStore(data_dir)
    assert len(store.list_public_sources()) == 1
