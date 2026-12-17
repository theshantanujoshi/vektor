"""Uvicorn runner for the `vektor ui` local dashboard command."""

from __future__ import annotations

import json
import os
import threading
import webbrowser
from pathlib import Path

import uvicorn
from rich.console import Console

from vektor.storage.store import LocalRunStore
from vektor.watcher.locking import WatcherLock
from vektor.web.app import create_app

_RELOAD_CONFIG_ENV = "VEKTOR_UI_RELOAD_CONFIG"


def create_reload_app():
    """Importable child-process factory with the parent CLI's explicit settings."""
    config = json.loads(os.environ[_RELOAD_CONFIG_ENV])
    return create_app(
        data_dir=Path(config["data_dir"]),
        enable_watcher=config["enable_watcher"],
        watcher_scan_existing=config["watcher_scan_existing"],
    )


def run_ui_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8420,
    data_dir: Path | None = None,
    open_browser: bool = True,
    reload: bool = False,
    enable_watcher: bool = True,
    watcher_scan_existing: bool = True,
) -> None:
    """Start the local FastAPI + built React SPA server on loopback."""
    console = Console()
    static_index = Path(__file__).resolve().parent / "static" / "index.html"
    url = f"http://{host}:{port}"

    if not static_index.is_file():
        console.print(
            "[yellow]Notice:[/yellow] Built SPA not found at "
            f"{static_index.parent}. API endpoints are active at {url}/api/*; "
            "run [bold]npm --prefix frontend run build[/bold] or use Vite at "
            "http://127.0.0.1:5173."
        )
    else:
        console.print(f"Serving vektor local dashboard at [bold]{url}[/bold]")

    store = LocalRunStore(data_dir)
    if not enable_watcher:
        console.print("Folder watcher: [yellow]disabled[/yellow] (--no-watch).")
    else:
        owner = WatcherLock.inspect_owner(store.base_dir / "watcher.lock")
        if owner is not None:
            console.print(
                f"Folder watcher: [cyan]external observer mode[/cyan] "
                f"(active lock held by PID {owner.pid}, mode={owner.mode})."
            )
        else:
            console.print("Folder watcher: [green]embedded active[/green].")

    if open_browser and static_index.is_file():
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()

    if reload:
        previous = os.environ.get(_RELOAD_CONFIG_ENV)
        os.environ[_RELOAD_CONFIG_ENV] = json.dumps(
            {
                "data_dir": str(store.base_dir.resolve()),
                "enable_watcher": enable_watcher,
                "watcher_scan_existing": watcher_scan_existing,
            }
        )
        try:
            uvicorn.run(
                "vektor.web.server:create_reload_app",
                factory=True,
                host=host,
                port=port,
                reload=True,
            )
        finally:
            if previous is None:
                os.environ.pop(_RELOAD_CONFIG_ENV, None)
            else:
                os.environ[_RELOAD_CONFIG_ENV] = previous
    else:
        app = create_app(
            store=store,
            enable_watcher=enable_watcher,
            watcher_scan_existing=watcher_scan_existing,
        )
        uvicorn.run(app, host=host, port=port)
