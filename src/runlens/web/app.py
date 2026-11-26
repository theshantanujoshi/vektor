"""FastAPI application factory serving /api/* routes and the local React SPA."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from runlens.storage.store import LocalRunStore
from runlens.web.dtos import ErrorDetail, ErrorEnvelope
from runlens.web.projections import ProjectionService
from runlens.web.routes import ApiError, build_api_router

_DEFAULT_STATIC_DIR = Path(__file__).resolve().parent / "static"
_DEFAULT_MAX_UPLOAD_BYTES = 50 * 1024 * 1024


def create_app(
    *,
    store: LocalRunStore | None = None,
    data_dir: Path | None = None,
    static_dir: Path | None = None,
    max_upload_bytes: int = _DEFAULT_MAX_UPLOAD_BYTES,
) -> FastAPI:
    """Create the local-first RunLens M2-A FastAPI application."""
    resolved_store = store or LocalRunStore(data_dir)
    resolved_static = Path(static_dir) if static_dir is not None else _DEFAULT_STATIC_DIR

    app = FastAPI(
        title="RunLens Local Dashboard API",
        version="0.2.0-m2a",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.state.store = resolved_store
    app.state.projections = ProjectionService(resolved_store)
    app.state.static_dir = resolved_static
    app.state.max_upload_bytes = max_upload_bytes

    # Restrict CORS strictly to local Vite development origins.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:5173",
            "http://localhost:5173",
        ],
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )

    @app.exception_handler(ApiError)
    async def _api_error_handler(_request: Request, exc: ApiError) -> JSONResponse:
        payload = ErrorEnvelope(
            error=ErrorDetail(code=exc.code, message=exc.message, details=exc.details)
        )
        return JSONResponse(status_code=exc.status_code, content=payload.model_dump(mode="json"))

    @app.exception_handler(RequestValidationError)
    async def _validation_error_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        payload = ErrorEnvelope(
            error=ErrorDetail(
                code="VALIDATION_ERROR",
                message="Request validation failed.",
                details={"errors": [dict(err) for err in exc.errors()]},
            )
        )
        return JSONResponse(status_code=422, content=payload.model_dump(mode="json"))

    @app.exception_handler(StarletteHTTPException)
    async def _http_error_handler(
        _request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        payload = ErrorEnvelope(
            error=ErrorDetail(
                code=f"HTTP_{exc.status_code}",
                message=str(exc.detail),
            )
        )
        return JSONResponse(status_code=exc.status_code, content=payload.model_dump(mode="json"))

    app.include_router(build_api_router())

    # Catch unknown /api/* routes before SPA fallback so API misses always return JSON 404.
    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    async def _api_not_found(rest: str) -> JSONResponse:
        payload = ErrorEnvelope(
            error=ErrorDetail(code="NOT_FOUND", message=f"Unknown API route: /api/{rest}")
        )
        return JSONResponse(status_code=404, content=payload.model_dump(mode="json"))

    assets_dir = resolved_static / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="spa-assets")

    @app.get("/{full_path:path}", include_in_schema=False, response_model=None)
    async def _serve_spa(full_path: str) -> Any:
        index_file = resolved_static / "index.html"
        if not index_file.is_file():
            payload = ErrorEnvelope(
                error=ErrorDetail(
                    code="SPA_NOT_BUILT",
                    message=(
                        "RunLens web UI bundle has not been built yet. "
                        "Run 'npm --prefix frontend run build' or start the Vite dev server "
                        "at http://127.0.0.1:5173."
                    ),
                )
            )
            return JSONResponse(status_code=503, content=payload.model_dump(mode="json"))

        if full_path:
            candidate = (resolved_static / full_path).resolve()
            static_root = resolved_static.resolve()
            if candidate.is_relative_to(static_root) and candidate.is_file():
                return FileResponse(candidate)
        return FileResponse(index_file)

    return app
