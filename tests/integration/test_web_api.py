"""Integration tests for M2-A FastAPI routes, 7-step UI workflow, and error envelopes."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from runlens.adapters.trackmania.synthetic import generate_synthetic_suite
from runlens.core.schema import DataSource, Provenance, PublicSourcePolicy, RunContext
from runlens.storage.store import LocalRunStore
from runlens.web.app import create_app


def _sample_openplanet_jsonl(map_uid: str = "UID_WEB_01", run_id: str = "web_op_1") -> bytes:
    meta = {
        "type": "metadata",
        "run_id": run_id,
        "map_uid": map_uid,
        "map_name": "Web Test Circuit",
        "ruleset": "standard_no_tas",
    }
    lines = [json.dumps(meta)]
    for i in range(60):
        z = i * 0.5
        lines.append(
            json.dumps(
                {
                    "t_ms": i * 17,
                    "pos": [0.0, 0.5, z],
                    "vel": [0.0, 0.0, 30.0],
                    "speed_ms": 30.0,
                    "steer": 0.0,
                    "throttle": 1.0,
                    "brake": 0.0,
                    "gear": 3,
                    "fl_surface": "Asphalt",
                    "ground_contact": True,
                }
            )
        )
    return ("\n".join(lines) + "\n").encode()


def test_web_api_full_7_step_loop_and_history(tmp_path: Path) -> None:
    store = LocalRunStore(tmp_path / "store")
    app = create_app(store=store)
    client = TestClient(app)

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert "trackmania_2020" in health.json()["supported_games"]

    # Step 1a: Seed synthetic baseline + reference runs from UI endpoint.
    seed_resp = client.post("/api/runs/synthetic-seed", json={"scenario": "baseline_suite"})
    assert seed_resp.status_code == 201, seed_resp.text
    seeded = seed_resp.json()
    comp_key = seeded["comparability_key"]
    player_runs = [r for r in seeded["created_runs"] if not r["is_reference"]]
    ref_runs = [r for r in seeded["created_runs"] if r["is_reference"]]
    assert len(player_runs) == 4
    assert len(ref_runs) == 3

    target_id = player_runs[-1]["run_id"]

    # Step 1b: Ingest an Openplanet JSONL file via multipart upload.
    upload_resp = client.post(
        "/api/runs/ingest",
        files={"file": ("run.jsonl", _sample_openplanet_jsonl(), "application/x-ndjson")},
        data={"player_id": "upload_tester", "is_reference": "false"},
    )
    assert upload_resp.status_code == 201, upload_resp.text
    assert upload_resp.json()["run_id"] == "web_op_1"

    runs_list = client.get("/api/runs")
    assert runs_list.status_code == 200
    assert len(runs_list.json()["runs"]) == 8

    detail_resp = client.get(f"/api/runs/{target_id}")
    assert detail_resp.status_code == 200
    assert detail_resp.json()["run"]["run_id"] == target_id

    # Step 2: Analyze target run against comparable references.
    analyze_resp = client.post(f"/api/runs/{target_id}/analyze", json={})
    assert analyze_resp.status_code == 200, analyze_resp.text
    analyzed = analyze_resp.json()
    assert analyzed["report"]["total_deficit_ms"] > 500.0
    assert "Most supported explanation" in analyzed["report"]["summary_markdown"]
    assert len(analyzed["hypotheses"]) >= 1
    hyp_id = analyzed["hypotheses"][0]["hypothesis_id"]

    # Step 3 & 4: Fetch projection for TrackCorridorMap, charts, attributions & hypothesis.
    proj_resp = client.get(f"/api/runs/{target_id}/projection")
    assert proj_resp.status_code == 200, proj_resp.text
    proj = proj_resp.json()
    assert len(proj["track"]["centerline_xz"]) > 100
    assert len(proj["track"]["valid_lines"]) >= 1
    assert len(proj["aligned"]["cum_delta_ms"]) == len(proj["aligned"]["s_grid_m"])
    assert len(proj["segment_outcomes"]) == 5
    assert proj["attributions"][0]["support_label"] == "most_supported_explanation"

    # Step 5-7: Generate follow-up complied runs and verify hypothesis.
    followup_seed = client.post(
        "/api/runs/synthetic-seed", json={"scenario": "followup_complied"}
    )
    assert followup_seed.status_code == 201
    followup_ids = [r["run_id"] for r in followup_seed.json()["created_runs"]]

    verify_resp = client.post(
        f"/api/hypotheses/{hyp_id}/verify",
        json={"followup_run_ids": followup_ids},
    )
    assert verify_resp.status_code == 200, verify_resp.text
    verdict = verify_resp.json()
    assert verdict["status"] == "supported"
    assert verdict["evaluation_summary"]["adhered_runs"] == 3
    assert verdict["evaluation_summary"]["exit_speed_preserved"] is True
    assert isinstance(verdict["evaluation_summary"]["adhered_runs"], int)

    hyps_resp = client.get(f"/api/hypotheses?comparability_key={comp_key}")
    assert hyps_resp.status_code == 200
    assert any(h["status"] == "supported" for h in hyps_resp.json())

    weak_resp = client.get(
        f"/api/history/weaknesses?player_id=local_player&comparability_key={comp_key}"
    )
    assert weak_resp.status_code == 200
    assert len(weak_resp.json()["items"]) >= 1


def test_web_api_error_envelopes_and_spa_fallback(tmp_path: Path) -> None:
    store = LocalRunStore(tmp_path / "store")
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<html><body>RunLens UI</body></html>", encoding="utf-8")

    # Seed incompatible comparability_key runs to verify 409/422 errors cleanly.
    suite = generate_synthetic_suite()
    p_run = suite["baseline_runs"][0]  # type: ignore[index]
    r_run = suite["refs"][0]  # type: ignore[index]
    tas_ctx: RunContext = r_run.context.model_copy(  # type: ignore[union-attr]
        update={
            "ruleset": "tas",
            "public_policy": PublicSourcePolicy(
                origin_url="https://tmtas.exchange/api/replays?track_id=1",
                license_name="tmtas_benchmark",
                allowed_uses=["benchmark_comparison"],
                ml_training_allowed=False,
            ),
        }
    )
    tas_ref = r_run.model_copy(update={"run_id": "tas_ref_1", "context": tas_ctx})  # type: ignore[union-attr]
    store.save_run(p_run)  # type: ignore[arg-type]
    store.save_run(tas_ref)
    store.save_public_source(
        "tmtas_1",
        tas_ctx.public_policy,  # type: ignore[arg-type]
        tmp_path / "tmtas.json",
    )

    app = create_app(store=store, static_dir=static_dir, max_upload_bytes=256)
    client = TestClient(app)

    # 404 on missing run and unknown /api route (never swallowed by SPA index.html).
    r404 = client.get("/api/runs/missing_run")
    assert r404.status_code == 404
    assert r404.json()["error"]["code"] == "RUN_NOT_FOUND"

    api_miss = client.get("/api/nonexistent-endpoint")
    assert api_miss.status_code == 404
    assert "error" in api_miss.json()

    # SPA serves index.html on root and client-side paths.
    spa_resp = client.get("/runs/some-id")
    assert spa_resp.status_code == 200
    assert "RunLens UI" in spa_resp.text

    # 409 when no comparable refs exist; 422 when explicitly referencing incompatible TAS run.
    no_ref = client.post(f"/api/runs/{p_run.run_id}/analyze", json={})  # type: ignore[union-attr]
    assert no_ref.status_code == 409
    assert no_ref.json()["error"]["code"] == "NO_COMPARABLE_REFERENCES"

    mismatch = client.post(
        f"/api/runs/{p_run.run_id}/analyze",  # type: ignore[union-attr]
        json={"reference_run_ids": ["tas_ref_1"]},
    )
    assert mismatch.status_code == 422
    assert mismatch.json()["error"]["code"] == "COMPARABILITY_MISMATCH"

    # Upload validation: 415 unsupported extension, 413 too large, 400 corrupt telemetry.
    bad_ext = client.post(
        "/api/runs/ingest",
        files={"file": ("malware.exe", b"MZ", "application/octet-stream")},
    )
    assert bad_ext.status_code == 415
    assert bad_ext.json()["error"]["code"] == "UNSUPPORTED_FORMAT"

    too_big = client.post(
        "/api/runs/ingest",
        files={"file": ("huge.jsonl", b"x" * 300, "application/x-ndjson")},
    )
    assert too_big.status_code == 413
    assert too_big.json()["error"]["code"] == "FILE_TOO_LARGE"

    bad_body = client.post(
        "/api/runs/ingest",
        files={"file": ("bad.jsonl", b"{not-json}\n", "application/x-ndjson")},
    )
    assert bad_body.status_code == 400
    assert bad_body.json()["error"]["code"] == "INVALID_TELEMETRY"

    policies = client.get("/api/public-sources")
    assert policies.status_code == 200
    assert policies.json()[0]["ml_training_allowed"] is False

    # Also verify explicit 503 SPA_NOT_BUILT behavior when static directory has no index.html.
    unbuilt_app = create_app(store=store, static_dir=tmp_path / "missing_static")
    unbuilt_client = TestClient(unbuilt_app)
    assert unbuilt_client.get("/api/health").json()["spa_built"] is False
    unbuilt_root = unbuilt_client.get("/")
    assert unbuilt_root.status_code == 503
    assert unbuilt_root.json()["error"]["code"] == "SPA_NOT_BUILT"

    # Also keep unused imports clean check.
    assert DataSource.PUBLIC_API.value == "public_api"
    assert Provenance is not None
