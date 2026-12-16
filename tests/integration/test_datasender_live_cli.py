"""Integration tests for `vektor overlay live` and DataSender TCP handshake."""

from __future__ import annotations

import json
import socket
import threading
import time
from pathlib import Path

from typer.testing import CliRunner

from vektor.cli import app as cli_app
from vektor.storage.store import LocalRunStore


def test_overlay_live_cli_connects_configures_and_records_jsonl(tmp_path: Path) -> None:
    capture_dir = tmp_path / "captures"
    data_dir = tmp_path / "data"
    received_commands: list[dict] = []

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.settimeout(5.0)
    srv.bind(("127.0.0.1", 0))
    port = int(srv.getsockname()[1])
    srv.listen(1)

    def _mock_datasender() -> None:
        conn, _ = srv.accept()
        with conn:
            conn.settimeout(0.05)
            buf = ""
            t_end = time.monotonic() + 2.0
            while time.monotonic() < t_end:
                if any(c.get("type") == "subscribe" for c in received_commands):
                    break
                try:
                    chunk = conn.recv(4096)
                except TimeoutError:
                    continue
                if not chunk:
                    break
                buf += chunk.decode("utf-8", errors="ignore")
                while "\n" in buf:
                    ln, buf = buf.split("\n", 1)
                    if ln.strip():
                        received_commands.append(json.loads(ln))

            msgs = [
                {
                    "type": "snapshot",
                    "source": "race_data",
                    "t": 10000,
                    "data": {"available": True, "map": "MOCK_UID_DS", "gameTime": 500},
                },
                {
                    "type": "snapshot",
                    "source": "vehicle_state",
                    "t": 10000,
                    "data": {
                        "available": True,
                        "t": 10000,
                        "pos": {"x": 0.0, "y": 0.5, "z": 0.0},
                        "worldVel": {"x": 0.0, "y": 0.0, "z": 25.0},
                        "dir": {"x": 0.0, "y": 0.0, "z": 1.0},
                        "up": {"x": 0.0, "y": 1.0, "z": 0.0},
                        "spd": 25.0,
                        "steer": 0.0,
                        "throttle": 1.0,
                        "brake": 0.0,
                        "gear": 3,
                        "rpm": 6000.0,
                        "matFL": 16,
                        "matFR": 16,
                        "matRL": 16,
                        "matRR": 16,
                        "groundContact": True,
                        "finished": False,
                        "engine": {"raceStartTime": 500},
                    },
                },
                {
                    "type": "snapshot",
                    "source": "vehicle_state",
                    "t": 10033,
                    "data": {
                        "available": True,
                        "t": 10033,
                        "pos": {"x": 0.0, "y": 0.5, "z": 0.8},
                        "worldVel": {"x": 0.0, "y": 0.0, "z": 25.5},
                        "dir": {"x": 0.0, "y": 0.0, "z": 1.0},
                        "up": {"x": 0.0, "y": 1.0, "z": 0.0},
                        "spd": 25.5,
                        "steer": 0.0,
                        "throttle": 1.0,
                        "brake": 0.0,
                        "gear": 3,
                        "rpm": 6100.0,
                        "matFL": 16,
                        "matFR": 16,
                        "matRL": 16,
                        "matRR": 16,
                        "groundContact": True,
                        "finished": False,
                        "engine": {"raceStartTime": 500},
                    },
                },
                {
                    "type": "snapshot",
                    "source": "vehicle_state",
                    "t": 10050,
                    "data": {
                        "available": True,
                        "t": 10050,
                        "pos": {"x": 0.0, "y": 0.5, "z": 1.3},
                        "worldVel": {"x": 0.0, "y": 0.0, "z": 26.0},
                        "dir": {"x": 0.0, "y": 0.0, "z": 1.0},
                        "up": {"x": 0.0, "y": 1.0, "z": 0.0},
                        "spd": 26.0,
                        "steer": 0.0,
                        "throttle": 1.0,
                        "brake": 0.0,
                        "gear": 3,
                        "rpm": 6200.0,
                        "matFL": 16,
                        "matFR": 16,
                        "matRL": 16,
                        "matRR": 16,
                        "groundContact": True,
                        "finished": True,
                        "engine": {"raceStartTime": 500},
                    },
                },
            ]
            for m in msgs:
                conn.sendall((json.dumps(m) + "\n").encode("utf-8"))
            time.sleep(0.2)
        srv.close()

    thread = threading.Thread(target=_mock_datasender, daemon=True)
    thread.start()

    runner = CliRunner()
    res = runner.invoke(
        cli_app,
        [
            "overlay",
            "live",
            "--port",
            str(port),
            "--capture-dir",
            str(capture_dir),
            "--no-hud",
            "--duration",
            "0.9",
            "--data-dir",
            str(data_dir),
        ],
    )
    thread.join(timeout=2.0)
    assert res.exit_code == 0, res.output

    cmd_types = [c["type"] for c in received_commands]
    assert "service.start" in cmd_types
    assert "tcp.set_broadcast_interval" in cmd_types
    assert "subscribe" in cmd_types

    saved = list((capture_dir / "MOCK_UID_DS").glob("*.jsonl"))
    assert len(saved) == 1
    assert LocalRunStore(data_dir).list_runs() == []  # CLI bridge stays read-only on vektor.db
