"""Uvicorn runner for the `runlens ui` local dashboard command."""

from __future__ import annotations

import threading
import webbrowser
from pathlib import Path

import uvicorn
from rich.console import Console

from runlens.web.app import create_app


def run_ui_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8420,
    data_dir: Path | None = None,
    open_browser: bool = True,
    reload: bool = False,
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
        console.print(f"Serving RunLens local dashboard at [bold]{url}[/bold]")

    if open_browser and static_index.is_file():
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()

    if reload:
        uvicorn.run("runlens.web.app:create_app", factory=True, host=host, port=port, reload=True)
    else:
        app = create_app(data_dir=data_dir)
        uvicorn.run(app, host=host, port=port)
