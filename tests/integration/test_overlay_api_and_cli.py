"""Integration tests for M2-C FastAPI overlay endpoints and `vektor overlay` CLI."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from vektor.adapters.trackmania.synthetic import generate_synthetic_suite
from vektor.cli import app as cli_app
from vektor.pipeline import analyze_run_against_references
from vektor.storage.store import LocalRunStore
from vektor.web.app import create_app


def test_overlay_api_endpoints_pinning_and_isolation(tmp_path: Path) -> None:
    store = LocalRunStore(tmp_path / "store")
    app = create_app(store=store, enable_watcher=False)
    client = TestClient(app, base_url="http://127.0.0.1")

    # Empty map context -> 404 structured ApiError envelope.
    missing = client.get("/api/overlay/brief", params={"map_uid": "UNKNOWN_MAP"})
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "OVERLAY_CONTEXT_NOT_FOUND"

    # Seed M1 synthetic suite & analyze baseline player run.
    seeded = client.post("/api/runs/synthetic-seed", json={"scenario": "baseline_suite"}).json()
    comp_key = seeded["comparability_key"]
    player_run = next(r for r in seeded["created_runs"] if not r["is_reference"])
    run_id = player_run["run_id"]
    map_uid = player_run["map_or_seed"]

    pre_brief = client.get("/api/overlay/brief", params={"map_uid": map_uid})
    assert pre_brief.status_code == 200
    assert pre_brief.json()["cues"] == []

    analyzed = client.post(f"/api/runs/{run_id}/analyze")
    assert analyzed.status_code == 200
    hyps = analyzed.json()["hypotheses"]
    assert len(hyps) >= 2
    assert all(h["status"] == "proposed" for h in hyps)

    brief_resp = client.get("/api/overlay/brief", params={"map_uid": map_uid})
    assert brief_resp.status_code == 200
    brief = brief_resp.json()
    assert brief["map_uid"] == map_uid
    assert brief["ruleset"] == "standard_no_tas"
    assert len(brief["cues"]) >= 1
    assert len(brief["track_points"]) >= 100

    # Pin secondary hypothesis cleanly -> persisted to ~/.vektor/overlay_prefs.json.
    target_hyp = hyps[1]
    pin_resp = client.post(
        "/api/overlay/pin",
        json={
            "map_uid": map_uid,
            "comparability_key": comp_key,
            "hypothesis_id": target_hyp["hypothesis_id"],
        },
    )
    assert pin_resp.status_code == 200
    assert (store.base_dir / "overlay_prefs.json").is_file()

    prefs_resp = client.get("/api/overlay/prefs")
    assert prefs_resp.status_code == 200
    pin_entry = prefs_resp.json()["pinned_by_map"][map_uid]
    assert pin_entry["hypothesis_id"] == target_hyp["hypothesis_id"]

    pinned_brief = client.get("/api/overlay/brief", params={"map_uid": map_uid}).json()
    assert pinned_brief["pinned_hypothesis_id"] == target_hyp["hypothesis_id"]
    assert pinned_brief["cues"][0]["hypothesis_id"] == target_hyp["hypothesis_id"]

    # Cross-map pin attempt fails cleanly.
    bad_pin = client.post(
        "/api/overlay/pin",
        json={"map_uid": "WRONG_MAP", "comparability_key": comp_key},
    )
    assert bad_pin.status_code == 404

    # Preview simulation endpoint returns brief + simulated frames including flash events.
    preview_resp = client.get(f"/api/overlay/preview/{run_id}")
    assert preview_resp.status_code == 200
    preview = preview_resp.json()
    assert preview["run_id"] == run_id
    assert len(preview["frames"]) > 100
    assert any(fr["flash"] is not None for fr in preview["frames"])

    # Unpin clears map entry cleanly.
    unpin_resp = client.post("/api/overlay/pin", json={"map_uid": map_uid, "clear": True})
    assert unpin_resp.status_code == 200
    assert map_uid not in unpin_resp.json()["pinned_by_map"]

    # M1 hypothesis state remains untouched (no auto-verification).
    hyps_after = client.get("/api/hypotheses", params={"comparability_key": comp_key}).json()
    assert all(h["status"] == "proposed" for h in hyps_after)


def test_overlay_cli_brief_and_preview(tmp_path: Path) -> None:
    data_dir = tmp_path / "cli_data"
    store = LocalRunStore(data_dir)
    suite = generate_synthetic_suite()
    player_run = suite["baseline_runs"][-1]
    for r in [*suite["refs"], player_run]:
        store.save_run(r)
    analyze_run_against_references(store, player_run_id=player_run.run_id)

    runner = CliRunner()
    brief_res = runner.invoke(
        cli_app,
        [
            "overlay",
            "brief",
            "--map-uid",
            "tm_synth_circuit_01",
            "--json",
            "--data-dir",
            str(data_dir),
        ],
    )
    assert brief_res.exit_code == 0, brief_res.output
    brief_data = json.loads(brief_res.output)
    assert brief_data["map_uid"] == "tm_synth_circuit_01"
    assert len(brief_data["track_points"]) >= 100
    assert len(brief_data["cues"]) >= 1

    preview_res = runner.invoke(
        cli_app,
        [
            "overlay",
            "preview",
            "--run-id",
            player_run.run_id,
            "--json",
            "--data-dir",
            str(data_dir),
        ],
    )
    assert preview_res.exit_code == 0, preview_res.output
    preview_data = json.loads(preview_res.output)
    assert preview_data["run_id"] == player_run.run_id
    assert len(preview_data["frames"]) == len(player_run.observations)
