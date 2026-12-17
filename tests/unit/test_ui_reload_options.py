from pathlib import Path


def test_reload_preserves_library_and_watcher_options(tmp_path, monkeypatch):
    from vektor.web import server

    captured = {}

    def run(target, **options):
        import importlib

        module, name = target.split(":")
        monkeypatch.setattr(server, "create_app", lambda **kw: captured.update(kw))
        getattr(importlib.import_module(module), name)()
        assert options["factory"] and options["reload"]

    monkeypatch.setattr(server.uvicorn, "run", run)
    server.run_ui_server(
        data_dir=tmp_path,
        reload=True,
        open_browser=False,
        enable_watcher=False,
        watcher_scan_existing=False,
    )
    assert Path(captured["data_dir"]) == tmp_path
    assert captured["enable_watcher"] is False
    assert captured["watcher_scan_existing"] is False
