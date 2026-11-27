"""Unit tests covering watcher path normalization and Openplanet capture discovery."""

from __future__ import annotations

import shutil
from pathlib import Path

from vektor.storage.store import LocalRunStore
from vektor.watcher.db import (
    WatcherStore,
    default_openplanet_runs_dir,
    normalize_path_str,
    source_id_for_path,
)
from vektor.watcher.readiness import SUPPORTED_TELEMETRY_EXTENSIONS
from vektor.watcher.service import TelemetryWatcherService, _TelemetryEventHandler

SAMPLE_CAPTURE = (
    Path(__file__).resolve().parents[2] / "examples" / "sample_openplanet_capture.jsonl"
)


def test_openplanet_default_dir_and_source_id_normalization(tmp_path: Path) -> None:
    default_dir = default_openplanet_runs_dir()
    assert default_dir.parts[-4:] == ("OpenplanetNext", "PluginStorage", "vektor", "runs")

    nested = tmp_path / "runs" / "sub" / ".."
    direct = tmp_path / "runs"
    nested.mkdir(parents=True, exist_ok=True)
    assert normalize_path_str(nested) == normalize_path_str(direct)
    assert source_id_for_path(nested) == source_id_for_path(direct)


def test_watcher_discovers_nested_openplanet_jsonl_and_skips_gbx(tmp_path: Path) -> None:
    assert ".jsonl" in SUPPORTED_TELEMETRY_EXTENSIONS
    assert ".gbx" not in SUPPORTED_TELEMETRY_EXTENSIONS
    assert _TelemetryEventHandler._is_candidate("ghost.Replay.Gbx") is None
    assert _TelemetryEventHandler._is_candidate("run.jsonl") is not None

    watch_root = tmp_path / "op_runs"
    nested_map = watch_root / "SAMPLE_UID_01"
    nested_map.mkdir(parents=True)
    capture = nested_map / "sample.jsonl"
    shutil.copyfile(SAMPLE_CAPTURE, capture)
    (nested_map / "ignored.Replay.Gbx").write_bytes(b"GBX")

    run_store = LocalRunStore(tmp_path / "vektor_home")
    watcher_store = WatcherStore(run_store.base_dir)
    watcher_store.upsert_source(
        watch_root,
        role="auto",
        recursive=True,
        enabled=True,
        auto_analyze=False,
        scan_existing=True,
    )
    service = TelemetryWatcherService(
        run_store=run_store,
        watcher_store=watcher_store,
        settle_seconds=0.0,
        scan_existing_default=True,
    )
    service.run_once(wait_for_settle=True)

    runs = run_store.list_runs()
    assert [r.run_id for r in runs] == ["op_SAMPLE_UID_01_001"]
    assert watcher_store.count_receipts_by_status().get("ingested") == 1
