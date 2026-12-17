"""FastAPI application factory serving /api/* routes and the local React SPA."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from vektor.intelligence.assistant import AssistantService
from vektor.narrator import (
    LocalOpenAIClient,
    NarratorLock,
    NarratorPrefsStore,
    NarratorStore,
    NarratorWorkerService,
)
from vektor.overlay.prefs import OverlayPrefsStore
from vektor.pipeline import RunExcludedError
from vektor.practice.fingerprint import DeletedRunTombstoneError
from vektor.practice.generations import DurablePinGenerationStore
from vektor.practice.narration import PracticeNarratorService
from vektor.practice.pins import SynchronizedOverlayPinClearExecutor
from vektor.practice.service import PracticeService
from vektor.practice.tombstones import (
    RunLifecycleEligibilityError,
    RunPendingDeletionError,
    TombstoneReadinessError,
)
from vektor.storage.comparability import (
    ComparabilityMigrationRequiredError,
    assert_comparability_ready,
)
from vektor.storage.store import LocalRunStore
from vektor.watcher.db import (
    WatcherStore,
    configure_wal_sqlite,
    default_openplanet_runs_dir,
)
from vektor.watcher.locking import WatcherLock
from vektor.watcher.service import TelemetryWatcherService
from vektor.web.dtos import ErrorDetail, ErrorEnvelope
from vektor.web.intelligence_routes import create_intelligence_router
from vektor.web.practice_routes import create_practice_router
from vektor.web.projections import ProjectionService
from vektor.web.routes import ApiError, build_api_router
from vektor.web.security import LocalRequestBoundary

_DEFAULT_STATIC_DIR = Path(__file__).resolve().parent / "static"
_DEFAULT_MAX_UPLOAD_BYTES = 50 * 1024 * 1024
logger = logging.getLogger(__name__)


def create_app(
    *,
    store: LocalRunStore | None = None,
    data_dir: Path | None = None,
    static_dir: Path | None = None,
    max_upload_bytes: int = _DEFAULT_MAX_UPLOAD_BYTES,
    enable_watcher: bool = True,
    watcher_scan_existing: bool = True,
    watcher_settle_seconds: float = 1.75,
    openplanet_default_dir: Path | None = None,
    enable_narrator: bool = True,
    narrator_transport: httpx.BaseTransport | None = None,
    enable_intelligence_worker: bool = True,
    intelligence_transport: httpx.BaseTransport | None = None,
) -> FastAPI:
    """Create the local-first vektor M2/M3 FastAPI application."""
    resolved_store = store or LocalRunStore(data_dir)
    configure_wal_sqlite(resolved_store.db_path)
    resolved_static = Path(static_dir) if static_dir is not None else _DEFAULT_STATIC_DIR
    try:
        assert_comparability_ready(resolved_store.base_dir)
    except ComparabilityMigrationRequiredError as exc:
        from vektor.web.migration import create_migration_app

        logger.warning("Library requires offline comparability migration: %s", exc)
        return create_migration_app(
            base_dir=resolved_store.base_dir, static_dir=resolved_static, detail=str(exc)
        )
    resolved_op_default = (
        Path(openplanet_default_dir)
        if openplanet_default_dir is not None
        else default_openplanet_runs_dir()
    )
    watcher_store = WatcherStore(resolved_store.base_dir)
    watcher_lock = WatcherLock(resolved_store.base_dir / "watcher.lock", mode="embedded")
    overlay_prefs = OverlayPrefsStore(resolved_store.base_dir)
    projections = ProjectionService(resolved_store)
    intelligence_service = AssistantService(
        resolved_store.base_dir,
        run_store=resolved_store,
        projections=projections,
        transport=intelligence_transport
        if intelligence_transport is not None
        else narrator_transport,
    )
    intelligence_indexer = intelligence_service.indexer
    intelligence_worker = intelligence_service.worker
    intelligence_worker.watch_sources = (resolved_op_default,)

    def on_store_mutated() -> None:
        projections.invalidate()
        try:
            intelligence_service.on_store_mutated()
        except Exception:
            logger.exception("Intelligence reconciliation deferred after store mutation")

    pin_generations = DurablePinGenerationStore(resolved_store.base_dir, prefs_store=overlay_prefs)
    pin_executor = SynchronizedOverlayPinClearExecutor(
        resolved_store.base_dir,
        prefs_store=overlay_prefs,
        pin_generation_provider=pin_generations,
        all_pin_writers_lifecycle_locked=True,
    )
    try:
        practice_service = PracticeService(
            base_dir=resolved_store.base_dir,
            run_store=resolved_store,
            watcher_store=watcher_store,
            pin_clear_executor=pin_executor,
            on_store_mutated=on_store_mutated,
        )
    except TombstoneReadinessError as exc:
        logger.warning("Practice service is unavailable: %s", exc)
        practice_service = None

    def on_ingested(run_id: str) -> None:
        projections.invalidate()
        if practice_service is not None:
            practice_service.record_ingested_run(run_id)
        try:
            intelligence_service.on_run_ingested(run_id)
        except Exception:
            logger.exception("Intelligence indexing deferred after ingestion")

    narrator_prefs = NarratorPrefsStore(resolved_store.base_dir)
    narrator_store = NarratorStore(resolved_store.base_dir)
    narrator_lock = NarratorLock(resolved_store.base_dir / "narrator.lock", mode="ui")
    narrator_client = LocalOpenAIClient(transport=narrator_transport)
    narrator_worker = NarratorWorkerService(
        run_store=resolved_store,
        narrator_store=narrator_store,
        prefs_store=narrator_prefs,
        client=narrator_client,
        lock=narrator_lock,
        capture_active=intelligence_worker.is_capture_active,
    )
    narrator_service = PracticeNarratorService(
        run_store=resolved_store,
        narrator_store=narrator_store,
        prefs_store=narrator_prefs,
        client=narrator_client,
        worker=narrator_worker if enable_narrator else None,
    )

    @asynccontextmanager
    async def lifespan(fastapi_app: FastAPI):
        service: TelemetryWatcherService | None = None
        try:
            if practice_service is not None:
                recovery = await run_in_threadpool(practice_service.reconcile)
                for detail in recovery.errors:
                    logger.warning("Practice recovery: %s", detail)
            intelligence_ready = True
            try:
                await run_in_threadpool(intelligence_indexer.reconcile_against_tombstones)
            except TombstoneReadinessError as exc:
                intelligence_ready = False
                logger.warning("Intelligence indexing unavailable until practice recovery: %s", exc)
            if enable_watcher:
                watcher_store.ensure_openplanet_default_source(resolved_op_default)
                if watcher_lock.acquire():
                    service = TelemetryWatcherService(
                        run_store=resolved_store,
                        watcher_store=watcher_store,
                        owner_mode="embedded",
                        settle_seconds=watcher_settle_seconds,
                        scan_existing_default=watcher_scan_existing,
                        on_ingested=on_ingested,
                        on_stopped=watcher_lock.release,
                    )
                    service.start()
                    fastapi_app.state.watcher_service = service
            if enable_narrator:
                narrator_worker.start()
            if enable_intelligence_worker and intelligence_ready:
                intelligence_worker.start()
            yield
        finally:
            intelligence_service.client.close_active()
            intelligence_worker.stop(timeout_s=2.0)
            if narrator_worker.is_running:
                narrator_worker.stop()
            stopped = service is None or service.stop()
            if stopped:
                fastapi_app.state.watcher_service = None
            if stopped and watcher_lock.acquired:
                watcher_lock.release()
            projections.close()

    app = FastAPI(
        title="vektor Local Dashboard API",
        version="0.4.0-m3",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.state.store = resolved_store
    app.state.projections = projections
    app.state.static_dir = resolved_static
    app.state.max_upload_bytes = max_upload_bytes
    app.state.watcher_store = watcher_store
    app.state.watcher_lock = watcher_lock
    app.state.watcher_service = None
    app.state.enable_watcher = enable_watcher
    app.state.openplanet_default_dir = resolved_op_default
    app.state.overlay_prefs = overlay_prefs
    app.state.pin_generations = pin_generations
    app.state.practice_service = practice_service
    app.state.on_ingested = on_ingested
    app.state.narrator_service = narrator_service
    app.state.narrator_worker = narrator_worker
    app.state.enable_narrator = enable_narrator
    app.state.intelligence_service = intelligence_service
    app.state.intelligence_indexer = intelligence_indexer
    app.state.intelligence_worker = intelligence_worker
    app.state.on_store_mutated = on_store_mutated

    # Restrict CORS strictly to local Vite development origins.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:5173",
            "http://localhost:5173",
        ],
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    app.add_middleware(LocalRequestBoundary)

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
                details={"errors": jsonable_encoder(exc.errors())},
            )
        )
        return JSONResponse(status_code=422, content=payload.model_dump(mode="json"))

    @app.exception_handler(RunExcludedError)
    @app.exception_handler(RunPendingDeletionError)
    @app.exception_handler(RunLifecycleEligibilityError)
    @app.exception_handler(DeletedRunTombstoneError)
    @app.exception_handler(TombstoneReadinessError)
    async def _lifecycle_error_handler(request: Request, exc: Exception) -> JSONResponse:
        if isinstance(exc, ComparabilityMigrationRequiredError):
            error = ApiError(503, "COMPARABILITY_MIGRATION_REQUIRED", str(exc))
        elif isinstance(exc, RunExcludedError):
            error = ApiError(409, "RUN_EXCLUDED", str(exc), {"run_ids": [exc.run_id]})
        elif isinstance(exc, RunPendingDeletionError):
            error = ApiError(409, "RUN_PENDING_DELETION", str(exc), {"run_ids": exc.run_ids})
        elif isinstance(exc, RunLifecycleEligibilityError):
            error = ApiError(409, "LIFECYCLE_STATE_CHANGED", str(exc), {"run_ids": exc.run_ids})
        elif isinstance(exc, DeletedRunTombstoneError):
            error = ApiError(
                409,
                "RUN_TOMBSTONED",
                str(exc),
                {"tombstone_id": exc.tombstone_id, "matched_by": exc.matched_by},
            )
        else:
            error = ApiError(503, "PRACTICE_STORE_UNREADY", str(exc))
        return await _api_error_handler(request, error)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error_handler(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        payload = ErrorEnvelope(
            error=ErrorDetail(
                code=f"HTTP_{exc.status_code}",
                message=str(exc.detail),
            )
        )
        return JSONResponse(status_code=exc.status_code, content=payload.model_dump(mode="json"))

    app.include_router(build_api_router())
    app.include_router(create_practice_router(practice_service))
    app.include_router(create_intelligence_router(intelligence_service))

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
                        "vektor web UI bundle has not been built yet. "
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
