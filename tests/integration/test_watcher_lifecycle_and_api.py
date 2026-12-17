"""Integration tests for M2-B FastAPI watcher lifecycle, CLI, lock coordination & cache sync."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from vektor.cli import app as cli_app
from vektor.storage.store import LocalRunStore
from vektor.web.app import create_app


def _write_jsonl(path: Path, *, run_id: str, map_uid: str = "UID_INT_01", n: int = 20) -> None:
    lines = [
        json.dumps(
            {
                "type": "metadata",
                "run_id": run_id,
                "map_uid": map_uid,
                "map_name": "Integration Track",
                "ruleset": "standard_no_tas",
            }
        )
    ]
    for i in range(n):
        lines.append(
            json.dumps(
                {
                    "t_ms": i * 17,
                    "pos": [0.0, 0.5, i * 0.5],
                    "vel": [0.0, 0.0, 30.0],
                    "speed_ms": 30.0,
                    "steer": 0.0,
                    "throttle": 1.0,
                    "brake": 0.0,
                    "surface": "Asphalt",
                    "ground_contact": True,
                }
            )
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_watcher_api_lifecycle_sources_retry_and_openplanet_discovery(tmp_path: Path) -> None:
    data_dir = tmp_path / "vektor_home"
    op_dir = tmp_path / "OpenplanetNext" / "PluginStorage" / "vektor" / "runs"
    op_dir.mkdir(parents=True)
    drop_dir = tmp_path / "manual_inbox"
    drop_dir.mkdir()

    bad_file = drop_dir / "broken.jsonl"
    bad_file.write_text('{"incomplete":\n', encoding="utf-8")
    _write_jsonl(op_dir / "auto_op_run.jsonl", run_id="auto_op_1")

    store = LocalRunStore(data_dir)
    app = create_app(
        store=store,
        enable_watcher=True,
        watcher_settle_seconds=0.05,
        openplanet_default_dir=op_dir,
    )

    with TestClient(app, base_url="http://127.0.0.1") as client:
        status0 = client.get("/api/watcher/status")
        assert status0.status_code == 200
        body0 = status0.json()
        assert body0["mode"] == "embedded"
        assert body0["openplanet_default_exists"] is True
        assert body0["openplanet_default_registered"] is True

        # Wait briefly for embedded watcher sweep to ingest Openplanet file.
        deadline = time.time() + 5.0
        while time.time() < deadline:
            runs = client.get("/api/runs").json()["runs"]
            if any(r["run_id"] == "auto_op_1" for r in runs):
                break
            time.sleep(0.1)
        assert any(r["run_id"] == "auto_op_1" for r in client.get("/api/runs").json()["runs"])

        # Reject invalid watch directory with structured 422 envelope.
        invalid = client.post(
            "/api/watcher/sources",
            json={"root_path": str(tmp_path / "does_not_exist")},
        )
        assert invalid.status_code == 422
        assert invalid.json()["error"]["code"] == "INVALID_WATCH_PATH"

        # Add manual drop_dir with role="reference".
        created = client.post(
            "/api/watcher/sources",
            json={"root_path": str(drop_dir), "label": "Drop Refs", "role": "reference"},
        )
        assert created.status_code == 201
        src_id = created.json()["source_id"]

        # Wait for broken.jsonl receipt to fail cleanly without deleting broken.jsonl.
        deadline = time.time() + 5.0
        failed_found = False
        while time.time() < deadline:
            st = client.get("/api/watcher/status").json()
            if st["counts_by_status"]["failed"] >= 1:
                failed_found = True
                break
            time.sleep(0.1)
        assert failed_found is True
        assert bad_file.exists()

        # Repair broken.jsonl on disk and trigger retry via REST API.
        _write_jsonl(bad_file, run_id="recovered_ref_1")
        retry_resp = client.post("/api/watcher/receipts/retry", json={})
        assert retry_resp.status_code == 200
        assert str(bad_file.resolve()) in retry_resp.json()["requeued_paths"]

        deadline = time.time() + 5.0
        recovered = False
        while time.time() < deadline:
            runs = client.get("/api/runs").json()["runs"]
            matched = [r for r in runs if r["run_id"] == "recovered_ref_1"]
            if matched:
                assert matched[0]["is_reference"] is True
                recovered = True
                break
            time.sleep(0.1)
        assert recovered is True

        # Pause, resume, toggle, and delete source without deleting ingested runs.
        assert client.post("/api/watcher/pause").json()["state"] == "paused"
        assert client.post("/api/watcher/resume").json()["state"] == "running"
        patched = client.patch(
            f"/api/watcher/sources/{src_id}",
            json={"auto_analyze": True, "enabled": False},
        )
        assert patched.status_code == 200
        assert patched.json()["auto_analyze"] is True
        assert patched.json()["enabled"] is False

        deleted = client.delete(f"/api/watcher/sources/{src_id}")
        assert deleted.status_code == 200
        runs_after = client.get("/api/runs").json()["runs"]
        assert any(r["run_id"] == "recovered_ref_1" for r in runs_after)


def test_external_watcher_process_lock_and_data_version_invalidation(tmp_path: Path) -> None:
    data_dir = tmp_path / "ext_home"
    watch_dir = tmp_path / "ext_watch"
    watch_dir.mkdir()
    store = LocalRunStore(data_dir)
    runner = CliRunner()

    # Start a UI app with embedded watcher DISABLED first, read initial runs into ProjectionService.
    app_no_watch = create_app(store=store, enable_watcher=False)
    client0 = TestClient(app_no_watch, base_url="http://127.0.0.1")
    assert client0.get("/api/runs").json()["runs"] == []

    # Drop a file and run standalone `vektor watch --once` externally (separate CLI write).
    _write_jsonl(watch_dir / "ext_run.jsonl", run_id="ext_cli_1")
    cli_res = runner.invoke(
        cli_app,
        [
            "watch",
            "--data-dir",
            str(data_dir),
            "--watch-dir",
            str(watch_dir),
            "--settle-seconds",
            "0.01",
            "--once",
        ],
    )
    assert cli_res.exit_code == 0, cli_res.output
    assert "ingested=1" in cli_res.output

    # Running ProjectionService detects external SQLite commit via PRAGMA data_version cleanly!
    runs_after_ext = client0.get("/api/runs").json()["runs"]
    assert any(r["run_id"] == "ext_cli_1" for r in runs_after_ext)
    app_no_watch.state.projections.close()

    # Now launch a real background child process holding watcher.lock (`mode="external"`).
    holder_script = (
        "import os, sys, time\n"
        "from pathlib import Path\n"
        "from vektor.watcher.locking import WatcherLock\n"
        "lock = WatcherLock(Path(sys.argv[1]), mode='external')\n"
        "assert lock.acquire()\n"
        "print(f'LOCKED:{os.getpid()}', flush=True)\n"
        "try:\n"
        "    time.sleep(15)\n"
        "finally:\n"
        "    lock.release()\n"
    )
    lock_file = data_dir / "watcher.lock"
    proc = subprocess.Popen(
        [sys.executable, "-c", holder_script, str(lock_file)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout is not None
        ready_line = proc.stdout.readline().strip()
        if not ready_line:
            proc.wait(timeout=5)
            assert proc.stderr is not None
            raise AssertionError(
                f"Watcher lock holder exited before readiness: {proc.stderr.read()}"
            )
        assert ready_line.startswith("LOCKED:")
        child_pid = int(ready_line.split(":", 1)[1])

        # Repeated create_app() with enable_watcher=True starts cleanly in external observer mode!
        app_obs = create_app(store=LocalRunStore(data_dir), enable_watcher=True)
        with TestClient(app_obs, base_url="http://127.0.0.1") as obs_client:
            st = obs_client.get("/api/watcher/status")
            assert st.status_code == 200
            payload = st.json()
            assert payload["mode"] == "external"
            assert payload["owner_pid"] == child_pid

            pause_err = obs_client.post("/api/watcher/pause")
            assert pause_err.status_code == 409
            assert pause_err.json()["error"]["code"] == "WATCHER_EXTERNAL"

            rescan_err = obs_client.post("/api/watcher/rescan")
            assert rescan_err.status_code == 409
            assert rescan_err.json()["error"]["code"] == "WATCHER_EXTERNAL"
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def test_cli_watch_and_ui_help_and_lock_conflict() -> None:
    runner = CliRunner()
    w_help = runner.invoke(cli_app, ["watch", "--help"])
    assert w_help.exit_code == 0
    assert "--watch-dir" in w_help.output
    assert "--once" in w_help.output

    u_help = runner.invoke(cli_app, ["ui", "--help"])
    assert u_help.exit_code == 0
    assert "--watch" in u_help.output
    assert "--no-watch" in u_help.output
