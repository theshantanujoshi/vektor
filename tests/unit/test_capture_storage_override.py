from pathlib import Path

from vektor.watcher.db import default_openplanet_runs_dir


def test_capture_storage_override(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("VEKTOR_CAPTURE_DIR", str(tmp_path / "captures"))
    assert default_openplanet_runs_dir() == (tmp_path / "captures").resolve()
    monkeypatch.delenv("VEKTOR_CAPTURE_DIR")
    assert default_openplanet_runs_dir() == (
        Path.home() / "OpenplanetNext" / "PluginStorage" / "vektor" / "runs"
    )
