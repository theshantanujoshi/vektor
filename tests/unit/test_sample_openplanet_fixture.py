"""Unit tests validating the tracked Openplanet JSONL example capture."""

from __future__ import annotations

from pathlib import Path

from vektor.pipeline import ingest_run
from vektor.storage.store import LocalRunStore
from vektor.watcher.readiness import probe_telemetry_file

SAMPLE_CAPTURE = (
    Path(__file__).resolve().parents[2] / "examples" / "sample_openplanet_capture.jsonl"
)


def test_sample_openplanet_capture_passes_readiness_and_ingest(tmp_path: Path) -> None:
    assert SAMPLE_CAPTURE.is_file()

    probe = probe_telemetry_file(SAMPLE_CAPTURE, role="auto")
    assert probe.candidate_run_id == "op_SAMPLE_UID_01_001"
    assert probe.player_id == "local_player"
    assert probe.is_reference is False
    assert len(probe.content_sha256) == 64

    store = LocalRunStore(tmp_path / "store")
    run = ingest_run(store, SAMPLE_CAPTURE)
    loaded = store.load_run(run.run_id)
    assert loaded.run_id == "op_SAMPLE_UID_01_001"
    assert loaded.context.map_or_seed == "SAMPLE_UID_01"
    assert loaded.context.ruleset == "standard_no_tas"
    assert len(loaded.observations) == 12
    assert loaded.observations[0].extras["surface"] == "asphalt"
    # The example contains only a short section, with no recorded finish.
    assert loaded.outcome.completed is False
    assert loaded.outcome.valid_run is False
