"""Opt-in Trackmania public reference client, licensing guard, and GBX header inspector."""

from __future__ import annotations

import json
import re
import struct
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict

from vektor.core.schema import PublicSourcePolicy
from vektor.storage.store import LocalRunStore

_TM2020_GHOST_CHUNK_BYTES = struct.pack("<I", 0x0309201D)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


class GbxHeaderInfo(BaseModel):
    """Metadata extracted from a GameBox (.gbx) header without executing binary simulation."""

    model_config = ConfigDict(frozen=True)

    is_valid_gbx: bool
    version: int
    class_id: str
    map_uid: str | None = None
    map_name: str | None = None
    race_time_ms: int | None = None
    author: str | None = None
    game_version: str | None = None
    has_tm2020_ghost_chunk: bool = False
    telemetry_extraction_supported: bool = False
    extraction_note: str


def inspect_gbx_header(path: Path, *, header_only: bool = False) -> GbxHeaderInfo:
    """Inspect GBX binary header & XML user-data block safely in pure Python."""
    if header_only:
        with path.open("rb") as source:
            data = source.read(65536)
    else:
        data = path.read_bytes()
    if len(data) < 13 or data[:3] != b"GBX":
        raise ValueError(f"{path} is not a valid GBX binary file (missing GBX magic header)")

    version = int(struct.unpack_from("<H", data, 3)[0])
    class_offset = 9 if version >= 4 else 8
    if len(data) < class_offset + 4:
        raise ValueError(f"{path} GBX header truncated before class ID")
    body_compressed = version >= 4 and len(data) > 7 and data[7] == ord("C")
    class_id_int = int(struct.unpack_from("<I", data, class_offset)[0])
    class_id_hex = f"0x{class_id_int:08X}"

    head_window = data[: min(len(data), 65536)]
    map_uid: str | None = None
    map_name: str | None = None
    race_time_ms: int | None = None
    author: str | None = None
    game_version: str | None = None

    start = head_window.find(b"<header")
    end = head_window.find(b"</header>", start) if start != -1 else -1
    if start != -1 and end != -1:
        raw_xml = head_window[start : end + len(b"</header>")].decode("utf-8", errors="replace")
        clean_xml = _CONTROL_CHAR_RE.sub("", raw_xml)
        try:
            root = ET.fromstring(clean_xml)
            game_version = root.attrib.get("exever")
            map_node = root.find("map")
            if map_node is not None:
                map_uid = map_node.attrib.get("uid")
                map_name = map_node.attrib.get("name")
            for tag in ("desc", "ident"):
                node = root.find(tag)
                if node is not None and not author:
                    author = node.attrib.get("author") or node.attrib.get("authorlogin")
            times_node = root.find("times")
            if times_node is not None:
                best = times_node.attrib.get("best")
                if best and best.isdigit():
                    race_time_ms = int(best)
        except ET.ParseError:
            pass

    is_tm2020_exever = bool(
        game_version and game_version[:4].isdigit() and int(game_version[:4]) >= 2020
    )
    is_tm2020_replay_class = class_id_int in (0x03093000, 0x03092000, 0x0309201D)
    has_tm2020_chunk = (_TM2020_GHOST_CHUNK_BYTES in data) or (
        is_tm2020_replay_class and (body_compressed or is_tm2020_exever)
    )
    note = (
        "Pure-Python GBX header inspector extracts metadata only; raw TM2020 0x0309201D "
        "ghost frame streams (including LZO-compressed bodies) require Openplanet "
        "VehicleState spectate capture or a future GBX.NET sidecar for 60Hz telemetry."
        if has_tm2020_chunk
        else "Pure-Python GBX header inspector extracts metadata only; use Openplanet capture "
        "or pre-parsed TMDojo telemetry for 60Hz trajectory analysis."
    )
    return GbxHeaderInfo(
        is_valid_gbx=True,
        version=version,
        class_id=class_id_hex,
        map_uid=map_uid,
        map_name=map_name,
        race_time_ms=race_time_ms,
        author=author,
        game_version=game_version,
        has_tm2020_ghost_chunk=has_tm2020_chunk,
        telemetry_extraction_supported=False,
        extraction_note=note,
    )


class TrackmaniaPublicClient:
    """Opt-in client for TrackmaniaExchange and TMTAS Exchange with explicit non-ML licensing."""

    def __init__(
        self,
        *,
        tmx_base_url: str = "https://trackmania.exchange",
        tmtas_base_url: str = "https://tmtas.exchange",
        transport: httpx.BaseTransport | None = None,
        timeout: float = 20.0,
    ) -> None:
        self.tmx_base_url = tmx_base_url.rstrip("/")
        self.tmtas_base_url = tmtas_base_url.rstrip("/")
        self._transport = transport
        self._timeout = timeout

    def _client(self) -> httpx.Client:
        return httpx.Client(
            transport=self._transport,
            timeout=self._timeout,
            follow_redirects=True,
            headers={"User-Agent": "vektor/0.1.0 (local-benchmark-comparison)"},
        )

    def get_map_info(self, track_id: int) -> dict[str, Any]:
        """Fetch public map metadata from TrackmaniaExchange."""
        url = f"{self.tmx_base_url}/api/maps/get_map_info/{track_id}"
        with self._client() as client:
            resp = client.get(url)
            resp.raise_for_status()
            data = resp.json()
        if not isinstance(data, dict):
            raise ValueError(f"Unexpected TMX map info response shape for track_id={track_id}")
        return data

    def download_tmx_replay(
        self,
        replay_id: int,
        dest_dir: Path,
        *,
        store: LocalRunStore | None = None,
    ) -> tuple[Path, PublicSourcePolicy]:
        """Download a TMX replay artifact and persist its non-ML PublicSourcePolicy."""
        url = f"{self.tmx_base_url}/replays/download/{replay_id}"
        with self._client() as client:
            resp = client.get(url)
            resp.raise_for_status()
            payload = resp.content

        dest_dir.mkdir(parents=True, exist_ok=True)
        out_path = dest_dir / f"tmx_replay_{replay_id}.Replay.Gbx"
        out_path.write_bytes(payload)

        policy = PublicSourcePolicy(
            origin_url=url,
            license_name="trackmania_exchange_benchmark",
            allowed_uses=["benchmark_comparison"],
            ml_training_allowed=False,
        )
        if store is not None:
            store.save_public_source(f"tmx_replay_{replay_id}", policy, out_path)
        return out_path, policy

    def fetch_tmtas_replays(
        self,
        track_id: int,
        *,
        dest_dir: Path | None = None,
        store: LocalRunStore | None = None,
    ) -> tuple[list[dict[str, Any]], PublicSourcePolicy]:
        """Fetch TMTAS Exchange replay records with explicit TAS/benchmark-only policy."""
        url = f"{self.tmtas_base_url}/api/replays"
        with self._client() as client:
            resp = client.get(url, params={"track_id": track_id})
            resp.raise_for_status()
            raw = resp.json()

        if isinstance(raw, list):
            replays = [r for r in raw if isinstance(r, dict)]
        elif isinstance(raw, dict):
            nested = raw.get("replays") or raw.get("results") or []
            replays = [r for r in nested if isinstance(r, dict)]
        else:
            replays = []

        policy = PublicSourcePolicy(
            origin_url=f"{url}?track_id={track_id}",
            license_name="tmtas_exchange_benchmark",
            allowed_uses=["benchmark_comparison"],
            ml_training_allowed=False,
        )
        artifact_ref = Path(f"tmtas://api/replays?track_id={track_id}")
        if dest_dir is not None:
            dest_dir.mkdir(parents=True, exist_ok=True)
            out_path = dest_dir / f"tmtas_track_{track_id}.json"
            out_path.write_text(json.dumps(replays, indent=2), encoding="utf-8")
            artifact_ref = out_path
        if store is not None:
            store.save_public_source(f"tmtas_track_{track_id}", policy, artifact_ref)
        return replays, policy
