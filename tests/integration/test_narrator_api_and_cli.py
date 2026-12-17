"""Integration tests for M3 FastAPI narrator endpoints, CLI commands, and isolation."""

from __future__ import annotations

import ast
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from vektor.adapters.trackmania.synthetic import generate_synthetic_suite
from vektor.cli import app as cli_app
from vektor.narrator.config import NarratorPrefsStore
from vektor.narrator.models import NarratorPrefs
from vektor.storage.store import LocalRunStore
from vektor.watcher.db import WatcherStore
from vektor.watcher.service import TelemetryWatcherService
from vektor.web.app import create_app


class _MockOpenAILoopbackServer:
    """Real loopback HTTP server implementing /v1/models and /v1/chat/completions."""

    def __init__(self) -> None:
        self.chat_calls: list[dict[str, Any]] = []
        self.models_calls: int = 0
        self.mode: str = "valid"
        self.lock = threading.Lock()

        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

            def do_GET(self) -> None:
                if self.path.endswith("/models"):
                    with outer.lock:
                        outer.models_calls += 1
                    payload = json.dumps(
                        {"data": [{"id": "qwen2.5:7b-instruct"}, {"id": "llama3.2:3b"}]}
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8")
                body = json.loads(raw)
                with outer.lock:
                    outer.chat_calls.append(body)
                    mode = outer.mode
                if mode == "offline":
                    self.send_response(503)
                    self.end_headers()
                    return

                user_txt = "\n".join(str(m.get("content", "")) for m in body.get("messages", []))
                content = _build_grounded_json_from_prompt(user_txt)
                payload = json.dumps(
                    {"choices": [{"message": {"content": content}}]}
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = int(self._server.server_address[1])
        self.base_url = f"http://127.0.0.1:{self.port}/v1"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> _MockOpenAILoopbackServer:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)


def _build_grounded_json_from_prompt(user_txt: str) -> str:
    marker = "Deterministic evidence:\n"
    idx = user_txt.find(marker)
    raw_json = user_txt[idx + len(marker) :] if idx >= 0 else user_txt
    ev = json.loads(raw_json)
    if ev.get("schema_version") == "m3_run_debrief_v1":
        primary = ev["attributions"][0]
        hyp = ev["hypotheses"][0]
        alt = next((a for a in ev["attributions"] if a["rank"] > 1), None)
        return json.dumps(
            {
                "headline": (
                    f"Primary loss in {primary['segment_id']} "
                    f"({ev['total_deficit_ms']:.0f} ms gap)"
                ),
                "causal_summary": (
                    f"{primary['primary_factor']} in {primary['segment_id']} accounts for "
                    f"{primary['deficit_ms_median']:.0f} ms."
                ),
                "priority_actions": [
                    {
                        "segment_id": hyp["segment_id"],
                        "hypothesis_id": hyp["hypothesis_id"],
                        "attribution_id": hyp["attribution_id"],
                        "action": hyp["recommended_drill"],
                        "target_summary": (
                            f"{hyp['target_predicates'][0]['metric_key']} "
                            f"{hyp['target_predicates'][0]['operator']} "
                            f"{hyp['target_predicates'][0]['target_low']} "
                            f"{hyp['target_predicates'][0]['unit']}"
                        ),
                    }
                ],
                "alternative_caveat": (
                    f"Alternative factor in {alt['segment_id']} ({alt['primary_factor']})."
                    if alt is not None
                    else None
                ),
                "confidence_note": "Hypotheses remain proposed pending follow-up runs.",
            }
        )

    status = str(ev["status"]).upper()
    if status == "SUPPORTED" and ev.get("observed_effect_ms") is not None:
        expl = (
            f"Verdict is SUPPORTED because observed gain of {ev['observed_effect_ms']:.2f} ms "
            f"exceeded threshold {ev['required_threshold_ms']:.2f} ms."
        )
        ev_text = (
            f"{ev['adhered_runs']} / {ev['followup_valid_runs']} runs adhered vs "
            f"95% noise {ev['baseline_noise_95_ms']:.2f} ms."
        )
    else:
        expl = f"Hypothesis {ev['hypothesis_id']} status is {status}."
        ev_text = (
            f"Target in {ev['segment_id']} aims to gain "
            f"{ev['expected_gain_ms_low']:.0f}-{ev['expected_gain_ms_high']:.0f} ms."
        )
    return json.dumps(
        {
            "headline": f"{status} in {ev['segment_id']}",
            "verdict_explanation": expl,
            "evidence_breakdown": ev_text,
            "next_step": "Continue structured practice and verify follow-up laps.",
            "caveat": None,
        }
    )


def test_narrator_api_endpoints_isolation_staleness_and_cli(tmp_path: Path) -> None:
    with _MockOpenAILoopbackServer() as llm:
        store = LocalRunStore(tmp_path / "home")
        app = create_app(
            store=store, enable_watcher=False, enable_narrator=True,
            openplanet_default_dir=tmp_path / "captures",
        )

        with TestClient(app, base_url="http://127.0.0.1") as client:
            # Seed synthetic baseline suite & analyze one player run.
            seeded = client.post(
                "/api/runs/synthetic-seed", json={"scenario": "baseline_suite"}
            ).json()
            player_runs = [r for r in seeded["created_runs"] if not r["is_reference"]]
            unanalyzed_id = player_runs[0]["run_id"]
            target_id = player_runs[-1]["run_id"]
            map_uid = player_runs[-1]["map_or_seed"]

            # 409 RUN_NOT_ANALYZED when requesting narration before analysis.
            not_analyzed = client.post(f"/api/runs/{unanalyzed_id}/narrate", json={})
            assert not_analyzed.status_code == 409
            assert not_analyzed.json()["error"]["code"] == "RUN_NOT_ANALYZED"

            # Analyze run & fetch projection + overlay brief -> ZERO LLM chat calls made!
            analyzed = client.post(f"/api/runs/{target_id}/analyze", json={}).json()
            hyp_id = analyzed["hypotheses"][0]["hypothesis_id"]
            proj = client.get(f"/api/runs/{target_id}/projection")
            assert proj.status_code == 200
            brief = client.get("/api/overlay/brief", params={"map_uid": map_uid})
            assert brief.status_code == 200
            assert llm.chat_calls == []

            # Reject remote endpoint without allow_remote=True.
            bad_cfg = client.patch(
                "/api/narrator/config",
                json={"base_url": "https://api.openai.com/v1", "allow_remote": False},
            )
            assert bad_cfg.status_code == 422
            assert bad_cfg.json()["error"]["code"] == "REMOTE_ENDPOINT_REJECTED"

            # Configure local loopback endpoint + model cleanly.
            ok_cfg = client.patch(
                "/api/narrator/config",
                json={"base_url": llm.base_url, "model": "qwen2.5:7b-instruct"},
            )
            assert ok_cfg.status_code == 200
            assert ok_cfg.json()["status_code"] == "ready"
            assert ok_cfg.json()["endpoint_reachable"] is True

            # POST 202 + single-flight dedupe + poll -> ready.
            n1 = client.post(f"/api/runs/{target_id}/narrate", json={})
            n2 = client.post(f"/api/runs/{target_id}/narrate", json={})
            assert n1.status_code == 202
            assert n2.status_code == 202
            nar_id = n1.json()["narration_id"]
            assert n2.json()["narration_id"] == nar_id

            deadline = time.monotonic() + 8.0
            final_rec = None
            while time.monotonic() < deadline:
                polled = client.get(f"/api/narrations/{nar_id}").json()
                if polled["status"] not in ("queued", "running"):
                    final_rec = polled
                    break
                time.sleep(0.05)
            assert final_rec is not None and final_rec["status"] == "ready"
            assert final_rec["is_stale"] is False
            assert len(llm.chat_calls) == 1
            assert llm.chat_calls[0]["stream"] is False

            # History endpoint returns run narrations.
            hist = client.get(f"/api/runs/{target_id}/narrations").json()
            assert len(hist) == 1 and hist[0]["narration_id"] == nar_id

            # Hypothesis narration -> verify -> stale -> re-narrate SUPPORTED.
            hn1 = client.post(f"/api/hypotheses/{hyp_id}/narrate", json={})
            assert hn1.status_code == 202
            h_nar_id = hn1.json()["narration_id"]
            while True:
                polled_h = client.get(f"/api/narrations/{h_nar_id}").json()
                if polled_h["status"] not in ("queued", "running"):
                    break
                time.sleep(0.05)
            assert polled_h["status"] == "ready"

            followup = client.post(
                "/api/runs/synthetic-seed", json={"scenario": "followup_complied"}
            ).json()
            f_ids = [r["run_id"] for r in followup["created_runs"]]
            ver = client.post(
                f"/api/hypotheses/{hyp_id}/verify", json={"followup_run_ids": f_ids}
            )
            assert ver.status_code == 200 and ver.json()["status"] == "supported"

            stale_h = client.get(f"/api/narrations/{h_nar_id}").json()
            assert stale_h["is_stale"] is True

            hn2 = client.post(f"/api/hypotheses/{hyp_id}/narrate", json={})
            assert hn2.status_code == 202
            assert hn2.json()["narration_id"] != h_nar_id
            while True:
                polled_h2 = client.get(f"/api/narrations/{hn2.json()['narration_id']}").json()
                if polled_h2["status"] not in ("queued", "running"):
                    break
                time.sleep(0.05)
            assert polled_h2["status"] == "ready"
            assert "SUPPORTED" in polled_h2["rendered_markdown"]

            # Offline endpoint produces unavailable without breaking deterministic API.
            llm.mode = "offline"
            off_nar = client.post(f"/api/runs/{target_id}/narrate", json={"force": True}).json()
            while True:
                polled_off = client.get(f"/api/narrations/{off_nar['narration_id']}").json()
                if polled_off["status"] not in ("queued", "running"):
                    break
                time.sleep(0.05)
            assert polled_off["status"] == "unavailable"
            assert client.get(f"/api/runs/{target_id}/projection").status_code == 200

        # CLI commands run cleanly after UI stops (standalone temporary worker per M3-CLI-01).
        llm.mode = "valid"
        runner = CliRunner()
        chk = runner.invoke(
            cli_app,
            ["narrate", "check", "--data-dir", str(store.base_dir), "--json"],
        )
        assert chk.exit_code == 0, chk.output
        assert json.loads(chk.output)["status_code"] == "ready"

        cli_nw = runner.invoke(
            cli_app,
            [
                "narrate",
                "run",
                target_id,
                "--data-dir",
                str(store.base_dir),
                "--force",
                "--no-wait",
                "--json",
            ],
        )
        assert cli_nw.exit_code == 0, cli_nw.output
        nw_data = json.loads(cli_nw.output)
        assert nw_data["status"] == "queued"
        assert nw_data["background_worker_active"] is False

        cli_run = runner.invoke(
            cli_app,
            [
                "narrate",
                "run",
                target_id,
                "--data-dir",
                str(store.base_dir),
                "--force",
                "--json",
            ],
        )
        assert cli_run.exit_code == 0, cli_run.output
        run_out = json.loads(cli_run.output)
        assert run_out["status"] == "ready"

        cli_st = runner.invoke(
            cli_app,
            [
                "narrate",
                "status",
                run_out["narration_id"],
                "--data-dir",
                str(store.base_dir),
                "--json",
            ],
        )
        assert cli_st.exit_code == 0, cli_st.output
        assert json.loads(cli_st.output)["narration_id"] == run_out["narration_id"]
        assert httpx is not None


def test_watcher_auto_analyze_zero_llm_calls_and_narrator_ast_boundary(tmp_path: Path) -> None:
    with _MockOpenAILoopbackServer() as llm:
        store = LocalRunStore(tmp_path / "home")
        NarratorPrefsStore(store.base_dir).save(
            NarratorPrefs(base_url=llm.base_url, model="qwen2.5:7b-instruct")
        )
        suite = generate_synthetic_suite()
        for r in suite["refs"]:  # type: ignore[attr-defined]
            store.save_run(r)  # type: ignore[arg-type]

        base_run = suite["baseline_runs"][-1]  # type: ignore[index]
        inbox = tmp_path / "inbox"
        inbox.mkdir()
        wstore = WatcherStore(store.base_dir)
        wstore.upsert_source(inbox, role="player", auto_analyze=True, scan_existing=True)

        lines = [
            json.dumps(
                {
                    "type": "metadata",
                    "run_id": "op_watch_m3",
                    "map_uid": base_run.context.map_or_seed,  # type: ignore[union-attr]
                    "ruleset": "standard_no_tas",
                    "patch": base_run.context.patch,  # type: ignore[union-attr]
                    "player_id": "local_player",
                }
            )
        ]
        for o in base_run.observations:  # type: ignore[union-attr]
            lines.append(
                json.dumps(
                    {
                        "t_ms": o.t_ms,
                        "pos": [o.pos.x, o.pos.y, o.pos.z],
                        "vel": [o.vel.x, o.vel.y, o.vel.z],
                        "speed_ms": o.speed_ms,
                        "steer": o.inputs["steer"],
                        "throttle": o.inputs["throttle"],
                        "brake": o.inputs["brake"],
                        "gear": o.extras.get("gear", 3),
                        "surface": o.extras.get("surface", "asphalt"),
                        "ground_contact": o.extras.get("ground_contact", True),
                    }
                )
            )
        (inbox / "watch_m3.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

        watcher = TelemetryWatcherService(
            run_store=store, watcher_store=wstore, settle_seconds=0.01
        )
        res = watcher.run_once(wait_for_settle=True)
        assert res["ingested"] == 1
        assert store.list_attributions("op_watch_m3")
        assert llm.chat_calls == []

    # Static AST check: src/vektor/narrator never invokes/imports analytical mutation or overlay.
    forbidden_names = {
        "analyze_run_against_references",
        "verify_hypothesis_on_runs",
        "evaluate_hypothesis",
        "OverlayBrief",
        "save_run",
        "save_attributions",
        "save_hypothesis",
    }
    narrator_files = sorted(Path("src/vektor/narrator").glob("*.py"))
    assert narrator_files
    for py_file in narrator_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                assert node.id not in forbidden_names, f"{py_file} referenced {node.id}"
            elif isinstance(node, ast.Attribute):
                assert node.attr not in forbidden_names, f"{py_file} accessed {node.attr}"
