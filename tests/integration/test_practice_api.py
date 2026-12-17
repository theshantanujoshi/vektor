"""Exercise practice workflows and error envelopes through the FastAPI application."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from vektor.adapters.trackmania.synthetic import (
    build_synthetic_circuit_geometry,
    generate_synthetic_suite,
)
from vektor.pipeline import analyze_run_against_references
from vektor.storage.store import LocalRunStore
from vektor.web.app import create_app


@pytest.fixture(scope="module")
def suite():
    return generate_synthetic_suite()


def _app(store: LocalRunStore):
    return create_app(store=store, enable_watcher=False, enable_narrator=False)


def test_session_curation_reference_and_progression(tmp_path: Path, suite) -> None:
    store = LocalRunStore(tmp_path)
    run, other = suite["baseline_runs"][:2]
    store.save_run(run)
    store.save_run(other)
    scope = {"player_id": run.player_id, "comparability_key": run.context.comparability_key()}

    with TestClient(_app(store), base_url="http://127.0.0.1") as client:
        invalid = client.post("/api/sessions", json={**scope, "title": " "})
        assert invalid.status_code == 422
        created = client.post("/api/sessions", json={**scope, "title": "Practice"})
        assert created.status_code == 201
        session_id = created.json()["session_id"]
        session_url = f"/api/sessions/{session_id}"
        assert client.get("/api/sessions", params={**scope, "status": "open"}).json() == [
            created.json()
        ]
        conflict = client.post("/api/sessions", json={**scope, "close_existing": False})
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "SESSION_CONFLICT"
        for run_id in (run.run_id, other.run_id):
            assigned = client.post(f"{session_url}/assign", json={"run_id": run_id})
            assert assigned.json()["session_id"] == session_id
        assert client.get(session_url).json()["run_ids"] == [run.run_id, other.run_id]
        renamed = client.patch(session_url, json={"title": "Practice A"})
        assert renamed.json()["title"] == "Practice A"
        split = client.post(f"{session_url}/split", json={"title": "B", "run_ids": [other.run_id]})
        assert split.status_code == 201
        assert client.get(session_url).json()["run_ids"] == [run.run_id]
        assert client.post(f"{session_url}/close").json()["status"] == "closed"
        assert client.post("/api/sessions/backfill", json=scope).json() is None

        run_url = f"/api/runs/{run.run_id}"
        assert client.get(f"{run_url}/curation").json() is None
        excluded = client.post(f"{run_url}/exclude", json={"reason": "Missed sector"})
        assert excluded.json()["curation_status"] == "excluded"
        assert client.get(f"{run_url}/curation").json() == excluded.json()
        summaries = {row["run_id"]: row for row in client.get("/api/runs").json()["runs"]}
        assert summaries[run.run_id]["curation_status"] == "excluded"
        assert summaries[other.run_id]["curation_status"] == "active"
        assert summaries[other.run_id]["inferred_wall_impact_count"] >= 0
        assert client.post(f"{run_url}/restore").json()["curation_status"] == "active"
        reference = client.post(f"{run_url}/reference", json={"is_reference": True})
        assert reference.json() == {"run_id": run.run_id, "is_reference": True}
        progression = client.get("/api/progression", params=scope)
        assert progression.status_code == 200
        assert [item["run_id"] for item in progression.json()["runs"]] == [other.run_id]


def test_delete_fence_cancellation_and_tombstone_restore(
    tmp_path: Path, suite, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = LocalRunStore(tmp_path)
    run = suite["baseline_runs"][0]
    store.save_run(run)
    app = _app(store)
    with TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False) as client:
        url = f"/api/runs/{run.run_id}"
        pin = {
            "map_uid": run.context.map_or_seed,
            "comparability_key": run.context.comparability_key(),
        }
        assert client.post("/api/overlay/pin", json=pin).status_code == 200

        def stop_after_recording(*args, **kwargs):
            raise RuntimeError("simulated interrupted deletion")

        with monkeypatch.context() as patch:
            patch.setattr(app.state.practice_service, "_advance", stop_after_recording)
            assert client.delete(url).status_code == 500
        assert client.get(f"{url}/curation").json()["curation_status"] == "deleting"
        assert client.get("/api/tombstones").json()[0]["pending_stage"] == "recorded"
        for blocked in (
            client.post(f"{url}/exclude"),
            client.post(f"{url}/analyze"),
            client.post(f"{url}/narrate"),
            client.get(f"{url}/narrations"),
            client.get(f"/api/overlay/preview/{run.run_id}"),
            client.post("/api/overlay/pin", json=pin),
        ):
            assert blocked.status_code == 409
            assert blocked.json()["error"]["code"] == "RUN_PENDING_DELETION"
        cancellation = client.post(f"{url}/cancel-delete")
        assert cancellation.status_code == 200
        assert cancellation.json()["complete_rollback"] is True

        deleted = client.delete(url, params={"reason": "Redundant capture"})
        assert deleted.status_code == 200
        assert deleted.json()["stage"] == "finalized"
        assert deleted.json()["pin_clear_status"] == "applied"
        assert client.get("/api/overlay/prefs").json()["pinned_by_map"] == {}
        assert client.delete(url).json()["already_deleted"] is True
        tombstone_id = deleted.json()["tombstone_id"]
        restore_url = f"/api/tombstones/{tombstone_id}/restore"
        assert client.post(restore_url, json={"reason": " "}).status_code == 422
        restored = client.post(restore_url, json={"reason": "Retest capture"})
        assert restored.status_code == 200
        assert restored.json()["future_ingestion_unblocked"] is True
        assert all(
            row["tombstone_id"] != tombstone_id for row in client.get("/api/tombstones").json()
        )
        all_tombstones = client.get("/api/tombstones", params={"include_restored": True})
        assert any(row["tombstone_id"] == tombstone_id for row in all_tombstones.json())


def test_cohort_http_workflow_and_reference_citation(tmp_path: Path, suite) -> None:
    store = LocalRunStore(tmp_path)
    target = suite["baseline_runs"][-1]
    refs = suite["refs"]
    track = build_synthetic_circuit_geometry(suite["spec"], refs)
    for run in [*refs, target]:
        store.save_run(run)
    _, hypotheses = analyze_run_against_references(
        store,
        player_run_id=target.run_id,
        reference_run_ids=[run.run_id for run in refs],
        track_geometry=track,
    )
    followup = suite["complied_runs"][0]
    store.save_run(followup)

    url = f"/api/hypotheses/{hypotheses[0].hypothesis_id}"
    run_url = f"/api/runs/{followup.run_id}"
    with TestClient(_app(store), base_url="http://127.0.0.1") as client:
        assert client.get(f"{url}/cohort").json() is None
        focused = client.post("/api/sessions", json={
            "player_id": target.player_id,
            "comparability_key": target.context.comparability_key(),
            "focus_hypothesis_id": hypotheses[0].hypothesis_id,
        })
        assert focused.status_code == 201
        cohort = client.get(f"{url}/cohort").json()
        assert cohort["focus_session_id"] == focused.json()["session_id"]
        assert client.post(f"{url}/cohort").json()["hypothesis_status"] == "testing"
        assert (
            client.post(f"{url}/verify-staged").json()["error"]["code"] == "LIFECYCLE_STATE_CHANGED"
        )
        assert client.post(f"{run_url}/exclude").status_code == 200
        staged_run = {"run_id": followup.run_id, "state": "included"}
        stage_blocked = client.post(f"{url}/staged-runs", json=staged_run)
        assert stage_blocked.status_code == 409
        assert stage_blocked.json()["error"]["code"] == "RUN_EXCLUDED"
        assert client.post(f"{run_url}/restore").status_code == 200
        assert client.post(f"{url}/staged-runs", json=staged_run).status_code == 200
        assert client.get(f"{url}/staged-runs").json() == [followup.run_id]
        verdict = client.post(f"{url}/verify-staged")
        assert verdict.status_code == 200
        assert verdict.json()["updated_hypothesis"]["status"] == "not_executed"
        assert client.post(f"{url}/continue").json()["hypothesis_status"] == "testing"
        assert client.post(f"{url}/reset").json()["hypothesis_status"] == "proposed"

        ref_url = f"/api/runs/{refs[0].run_id}"
        assert client.post(f"{ref_url}/exclude").status_code == 200
        for blocked in (
            client.post(f"{url}/narrate"),
            client.post(f"/api/runs/{target.run_id}/narrate"),
            client.get(f"{url}/narrations"),
        ):
            assert blocked.json()["error"]["code"] == "RUN_EXCLUDED"
        assert client.post(f"{ref_url}/restore").status_code == 200
        cited = client.delete(ref_url)
        assert cited.status_code == 409
        assert cited.json()["error"]["code"] == "REFERENCE_IN_USE"


def test_upload_respects_legacy_raw_only_tombstone(tmp_path: Path) -> None:
    store = LocalRunStore(tmp_path)
    app = _app(store)
    fixture = Path(__file__).resolve().parents[2] / "examples" / "sample_openplanet_capture.jsonl"
    capture = fixture.read_bytes()
    files = {"file": ("capture.jsonl", capture, "application/x-ndjson")}
    with TestClient(app, base_url="http://127.0.0.1") as client:
        first = client.post("/api/runs/ingest", files=files, data={"run_id": "first-upload"})
        assert first.status_code == 201
        with app.state.practice_service.practice_store.write() as conn:
            conn.execute(
                """
                INSERT INTO deleted_tombstones (
                    tombstone_id, run_id, comparability_key, raw_file_sha256, deleted_at, created_at
                ) VALUES ('raw-only', 'older-run', ?, ?, '2026-01-01', '2026-01-01')
                """,
                (first.json()["comparability_key"], sha256(capture).hexdigest()),
            )
        result = client.post("/api/runs/ingest", files=files, data={"run_id": "renamed-upload"})
        assert result.status_code == 409
        assert result.json()["error"]["code"] == "RUN_TOMBSTONED"
        assert result.json()["error"]["details"]["matched_by"] == "raw_file_sha256"


def test_corrupt_practice_store_only_disables_practice_routes(tmp_path: Path) -> None:
    store = LocalRunStore(tmp_path)
    (tmp_path / "practice.db").mkdir()
    with TestClient(_app(store), base_url="http://127.0.0.1") as client:
        assert client.get("/api/health").status_code == 200
        response = client.get("/api/sessions")
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "PRACTICE_STORE_UNREADY"
