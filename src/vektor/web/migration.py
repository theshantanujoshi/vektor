"""Keep the local dashboard reachable when an old library needs migration."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from vektor.web.security import LocalRequestBoundary


def create_migration_app(*, base_dir: Path, static_dir: Path, detail: str) -> FastAPI:
    """Serve recovery guidance and static UI without starting data workers."""
    app = FastAPI(title="Vektor library recovery", docs_url=None, openapi_url=None)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["*"],
    )
    app.add_middleware(LocalRequestBoundary)

    @app.get("/api/health")
    def health():
        return {
            "status": "migration_required", "data_dir": str(base_dir),
            "spa_built": (static_dir / "index.html").is_file(),
            "supported_games": ["trackmania_2020", "trackmania"],
            "detail": detail,
        }

    @app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    def unavailable(path: str):
        return JSONResponse(
            {"error": {"code": "COMPARABILITY_MIGRATION_REQUIRED", "message": detail}},
            status_code=503,
        )

    @app.get("/{path:path}")
    def static(path: str):
        root = static_dir.resolve()
        candidate = (root / path).resolve()
        if candidate.is_relative_to(root) and candidate.is_file():
            return FileResponse(candidate)
        if (root / "index.html").is_file():
            return FileResponse(root / "index.html")
        return unavailable(path)

    return app
