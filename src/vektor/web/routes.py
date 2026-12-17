"""FastAPI /api/* routes wrapping frozen M1 pipeline and M2-A read-only projections."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, Query, Request, UploadFile

from vektor.adapters.trackmania.synthetic import (
    _build_circuit_spec,
    generate_synthetic_suite,
    simulate_synthetic_run,
)
from vektor.core.schema import CanonicalRun, PublicSourcePolicy
from vektor.narrator import (
    NarrationRecord,
    NarratorService,
    RemoteEndpointRejectedError,
    RunNotAnalyzedError,
)
from vektor.overlay import (
    OverlayBrief,
    OverlayNoReferencesError,
    OverlayNotFoundError,
    OverlayPrefs,
    OverlayPrefsStore,
    OverlayValidationError,
    compile_overlay_brief,
    simulate_overlay_on_run,
)
from vektor.pipeline import (
    analyze_run_against_references,
    default_registry,
    ingest_run,
    verify_hypothesis_on_runs,
)
from vektor.practice.fingerprint import DeletedRunTombstoneError
from vektor.practice.narration import (
    assert_practice_runs_eligible,
    check_narration_target,
    hypothesis_citations,
)
from vektor.practice.tombstones import (
    RunPendingDeletionError,
    TombstoneReadinessError,
    check_ingestion_tombstone,
    lifecycle_operation_lock,
    list_excluded_run_ids,
    list_pending_delete_run_ids,
)
from vektor.storage.store import LocalRunStore, RunIdentityConflictError
from vektor.watcher.db import (
    WatcherStore,
    default_openplanet_runs_dir,
    normalize_path,
    normalize_path_str,
)
from vektor.watcher.locking import WatcherLock
from vektor.web.dtos import (
    AnalysisResultDTO,
    AnalyzeRequestDTO,
    CreateWatchSourceRequest,
    HealthDTO,
    HypothesisViewDTO,
    IngestReceiptDTO,
    NarrateRequestDTO,
    NarratorConfigUpdateDTO,
    NarratorStatusDTO,
    OverlayPinRequestDTO,
    OverlayPreviewDTO,
    RescanResponseDTO,
    RetryReceiptsRequest,
    RetryReceiptsResponseDTO,
    RunDetailDTO,
    RunListResponseDTO,
    RunProjectionDTO,
    RunSummaryDTO,
    SyntheticSeedRequest,
    SyntheticSeedResponseDTO,
    UpdateWatchSourceRequest,
    VerifyRequestDTO,
    WatcherModeLiteral,
    WatcherStateLiteral,
    WatcherStatusDTO,
    WatchSourceDTO,
    WeaknessSummaryDTO,
)
from vektor.web.projections import ProjectionService

_ALLOWED_UPLOAD_EXTENSIONS = {".jsonl", ".ndjson", ".csv", ".json"}


class ApiError(Exception):
    """Domain error mapped cleanly to ErrorEnvelope JSON responses."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


def _get_store(request: Request) -> LocalRunStore:
    return request.app.state.store  # type: ignore[no-any-return]


def _get_projections(request: Request) -> ProjectionService:
    return request.app.state.projections  # type: ignore[no-any-return]


def _get_watcher_store(request: Request) -> WatcherStore:
    return request.app.state.watcher_store  # type: ignore[no-any-return]


def _get_overlay_prefs(request: Request) -> OverlayPrefsStore:
    prefs = getattr(request.app.state, "overlay_prefs", None)
    if prefs is not None:
        return prefs  # type: ignore[no-any-return]
    return OverlayPrefsStore(_get_store(request).base_dir)


def _get_narrator(request: Request) -> NarratorService:
    return request.app.state.narrator_service  # type: ignore[no-any-return]


def _narrator_status_dto(service: NarratorService) -> NarratorStatusDTO:
    probe, queued, running, active = service.get_status()
    return NarratorStatusDTO(
        **probe.model_dump(),
        queued_count=queued,
        running_count=running,
        worker_active=active,
    )


def _source_to_dto(src: Any) -> WatchSourceDTO:
    return WatchSourceDTO(
        source_id=src.source_id,
        root_path=src.root_path,
        label=src.label,
        role=src.role,
        recursive=src.recursive,
        enabled=src.enabled,
        auto_analyze=src.auto_analyze,
        scan_existing=src.scan_existing,
        is_default_openplanet=src.is_default_openplanet,
        exists_on_disk=Path(src.root_path).is_dir(),
        created_at=src.created_at,
        updated_at=src.updated_at,
    )


def _resolve_watcher_mode_state(
    request: Request,
) -> tuple[WatcherModeLiteral, WatcherStateLiteral, int | None, int, str | None, str | None]:
    wstore = _get_watcher_store(request)
    rt = wstore.get_runtime_state()
    service = getattr(request.app.state, "watcher_service", None)
    lock_obj: WatcherLock | None = getattr(request.app.state, "watcher_lock", None)
    counts = wstore.count_receipts_by_status()

    if service is not None and service.is_running:
        state: WatcherStateLiteral = "paused" if service.is_paused else rt.state
        if state == "disabled":
            state = "running"
        return (
            "embedded",
            state,
            os.getpid(),
            service.pending_count(),
            rt.last_scan_at,
            rt.last_error,
        )

    owner = WatcherLock.inspect_owner(lock_obj.lock_path) if lock_obj is not None else None
    if owner is not None:
        ext_state: WatcherStateLiteral = (
            rt.state if rt.state in ("running", "paused", "error") else "observer"
        )
        return (
            "external",
            ext_state,
            owner.pid,
            counts.get("pending_settle", 0),
            rt.last_scan_at,
            rt.last_error,
        )

    return (
        "disabled",
        "disabled",
        None,
        counts.get("pending_settle", 0),
        rt.last_scan_at,
        rt.last_error,
    )


def _build_watcher_status(request: Request) -> WatcherStatusDTO:
    wstore = _get_watcher_store(request)
    sources = wstore.list_sources()
    receipts = wstore.list_receipts(limit=40)
    counts = wstore.count_receipts_by_status()
    rt = wstore.get_runtime_state()
    mode, state, owner_pid, pending_cnt, last_scan_at, last_error = _resolve_watcher_mode_state(
        request
    )
    default_dir: Path = getattr(
        request.app.state, "openplanet_default_dir", default_openplanet_runs_dir()
    )
    default_norm = normalize_path_str(default_dir)
    registered = any(normalize_path_str(s.root_path) == default_norm for s in sources)

    return WatcherStatusDTO(
        mode=mode,
        state=state,
        owner_pid=owner_pid,
        revision=rt.revision,
        last_scan_at=last_scan_at,
        last_error=last_error,
        active_pending_count=pending_cnt,
        counts_by_status=counts,
        openplanet_default_dir=default_norm,
        openplanet_default_exists=default_dir.is_dir(),
        openplanet_default_registered=registered,
        sources=[_source_to_dto(s) for s in sources],
        recent_receipts=[
            IngestReceiptDTO(
                source_path=r.source_path,
                filename=Path(r.source_path).name,
                source_id=r.source_id,
                status=r.status,
                run_id=r.run_id,
                duplicate_of_path=r.duplicate_of_path,
                is_reference=r.is_reference,
                analysis_status=r.analysis_status,
                attempt_count=r.attempt_count,
                last_error=r.last_error,
                source_missing=r.source_missing,
                first_seen_at=r.first_seen_at,
                updated_at=r.updated_at,
            )
            for r in receipts
        ],
    )


def build_api_router() -> APIRouter:
    """Create the FastAPI /api router exposing M1 state and workflows."""
    router = APIRouter(prefix="/api")

    @router.get("/health", response_model=HealthDTO)
    def health(request: Request) -> HealthDTO:
        store = _get_store(request)
        static_dir: Path = request.app.state.static_dir
        spa_built = (static_dir / "index.html").is_file()
        return HealthDTO(
            data_dir=str(store.base_dir),
            spa_built=spa_built,
            supported_games=default_registry().supported(),
        )

    @router.get("/runs", response_model=RunListResponseDTO)
    def list_runs(
        request: Request,
        comparability_key: str | None = None,
        is_reference: bool | None = None,
        player_id: str | None = None,
    ) -> RunListResponseDTO:
        proj = _get_projections(request)
        return proj.list_runs_grouped(
            comparability_key=comparability_key,
            is_reference=is_reference,
            player_id=player_id,
        )

    @router.post("/runs/ingest", status_code=201, response_model=RunSummaryDTO)
    async def ingest_uploaded_run(
        request: Request,
        file: Annotated[UploadFile, File()],
        game: Annotated[str, Form()] = "trackmania_2020",
        player_id: Annotated[str, Form()] = "local_player",
        is_reference: Annotated[bool, Form()] = False,
        map_uid: Annotated[str | None, Form()] = None,
        ruleset: Annotated[str | None, Form()] = None,
        patch: Annotated[str | None, Form()] = None,
        run_id: Annotated[str | None, Form()] = None,
    ) -> RunSummaryDTO:
        store = _get_store(request)
        proj = _get_projections(request)
        max_bytes: int = int(request.app.state.max_upload_bytes)

        filename = Path(file.filename or "upload.jsonl").name
        suffix = Path(filename).suffix.lower()
        if suffix not in _ALLOWED_UPLOAD_EXTENSIONS:
            raise ApiError(
                415,
                "UNSUPPORTED_FORMAT",
                f"Unsupported extension '{suffix}'. Allowed: .jsonl, .ndjson, .csv, .json",
            )

        raw_bytes = await file.read(max_bytes + 1)
        if len(raw_bytes) > max_bytes:
            raise ApiError(
                413,
                "FILE_TOO_LARGE",
                f"Upload exceeds maximum allowed size of {max_bytes} bytes.",
            )

        overrides: dict[str, Any] = {}
        if map_uid:
            overrides["map_or_seed"] = map_uid
        if ruleset:
            overrides["ruleset"] = ruleset
        if patch:
            overrides["patch"] = patch

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_file = Path(tmpdir) / f"telemetry{suffix}"
            tmp_file.write_bytes(raw_bytes)
            try:
                saved = ingest_run(
                    store,
                    tmp_file,
                    game=game,
                    player_id=player_id,
                    is_reference=is_reference,
                    context_overrides=overrides or None,
                    run_id=run_id or None,
                )
            except RunIdentityConflictError as exc:
                raise ApiError(409, "RUN_IDENTITY_CONFLICT", str(exc)) from exc
            except KeyError as exc:
                raise ApiError(400, "UNSUPPORTED_GAME", str(exc)) from exc
            except (DeletedRunTombstoneError, RunPendingDeletionError, TombstoneReadinessError):
                raise
            except Exception as exc:
                raise ApiError(
                    400,
                    "INVALID_TELEMETRY",
                    f"Could not parse telemetry file '{filename}': {exc}",
                ) from exc

        request.app.state.on_ingested(saved.run_id)
        return proj.summarize_run(
            saved, has_attributions=bool(store.list_attributions(saved.run_id))
        )

    @router.post("/runs/synthetic-seed", status_code=201, response_model=SyntheticSeedResponseDTO)
    def seed_synthetic_runs(
        request: Request,
        body: SyntheticSeedRequest,
    ) -> SyntheticSeedResponseDTO:
        store = _get_store(request)
        proj = _get_projections(request)
        scenario = body.scenario
        created: list[CanonicalRun] = []

        if scenario == "baseline_suite":
            suite = generate_synthetic_suite()
            refs = suite["refs"]
            base_runs = suite["baseline_runs"]
            assert isinstance(refs, list) and isinstance(base_runs, list)
            created.extend(refs)  # type: ignore[arg-type]
            created.extend(base_runs)  # type: ignore[arg-type]
        elif scenario in ("followup_complied", "followup_not_executed", "followup_refuted_line"):
            suite = generate_synthetic_suite()
            key_map = {
                "followup_complied": "complied_runs",
                "followup_not_executed": "not_exec_runs",
                "followup_refuted_line": "refuted_runs",
            }
            batch = suite[key_map[scenario]]
            assert isinstance(batch, list)
            if body.seed is not None:
                spec = suite["spec"]
                created.extend(
                    simulate_synthetic_run(
                        spec,  # type: ignore[arg-type]
                        run_id=f"player_{scenario}_{body.seed}_{i}",
                        player_id="local_player",
                        scenario=scenario,
                        seed=body.seed + i,
                    )
                    for i in range(1, 4)
                )
            else:
                created.extend(batch)  # type: ignore[arg-type]
        elif scenario == "ref_alt_line":
            spec = _build_circuit_spec()
            seed_val = body.seed if body.seed is not None else 150
            created.append(
                simulate_synthetic_run(
                    spec,
                    run_id="ref_wide_alt" if body.seed is None else f"ref_wide_alt_{seed_val}",
                    player_id="pro_alt",
                    scenario="ref_wide_alt",
                    seed=seed_val,
                    is_reference=True,
                )
            )
        elif scenario == "route_divergence":
            spec = _build_circuit_spec()
            seed_val = body.seed if body.seed is not None else 600
            created.append(
                simulate_synthetic_run(
                    spec,
                    run_id="player_route_div" if body.seed is None else f"player_div_{seed_val}",
                    player_id="local_player",
                    scenario="route_divergence",
                    seed=seed_val,
                )
            )
        else:
            raise ApiError(400, "UNKNOWN_SCENARIO", f"Unsupported scenario: {scenario}")

        with lifecycle_operation_lock(store.base_dir):
            for run in created:
                match = check_ingestion_tombstone(store.base_dir, run, None)
                if match is not None:
                    raise DeletedRunTombstoneError(
                        tombstone_id=match.tombstone_id, run_id=run.run_id,
                        comparability_key=match.comparability_key, matched_by=match.matched_by,
                        reason=match.reason,
                    )
            for run in created:
                store.save_run(run)
                request.app.state.on_ingested(run.run_id)

        comp_key = created[0].context.comparability_key()
        return SyntheticSeedResponseDTO(
            scenario=scenario,
            comparability_key=comp_key,
            created_runs=[proj.summarize_run(r) for r in created],
            track_seeded=(scenario == "baseline_suite"),
        )

    @router.get("/runs/{run_id}", response_model=RunDetailDTO)
    def get_run_detail(request: Request, run_id: str) -> RunDetailDTO:
        proj = _get_projections(request)
        try:
            return proj.get_run_detail(run_id)
        except KeyError as exc:
            raise ApiError(404, "RUN_NOT_FOUND", str(exc)) from exc

    @router.post("/runs/{run_id}/analyze", response_model=AnalysisResultDTO)
    def analyze_run(
        request: Request,
        run_id: str,
        body: AnalyzeRequestDTO | None = None,
    ) -> AnalysisResultDTO:
        store = _get_store(request)
        proj = _get_projections(request)
        ref_ids = body.reference_run_ids if body else None
        assert_practice_runs_eligible(store.base_dir, [run_id, *(ref_ids or [])])
        try:
            player_run = store.load_run(run_id)
        except KeyError as exc:
            raise ApiError(404, "RUN_NOT_FOUND", str(exc)) from exc

        try:
            report, hypotheses = analyze_run_against_references(
                store,
                player_run_id=run_id,
                reference_run_ids=ref_ids,
            )
        except KeyError as exc:
            raise ApiError(404, "RUN_NOT_FOUND", str(exc)) from exc
        except ValueError as exc:
            msg = str(exc)
            if "No comparable reference runs found" in msg:
                raise ApiError(409, "NO_COMPARABLE_REFERENCES", msg) from exc
            if "not comparable" in msg:
                raise ApiError(422, "COMPARABILITY_MISMATCH", msg) from exc
            raise ApiError(400, "ANALYSIS_ERROR", msg) from exc

        proj.invalidate()
        snapshot_id = f"snap_{run_id}_{player_run.context.comparability_key()}"
        return AnalysisResultDTO(
            report=report,
            attributions=report.attributions,
            hypotheses=[HypothesisViewDTO.from_m1(h) for h in hypotheses],
            snapshot_id=snapshot_id,
        )

    @router.get("/runs/{run_id}/projection", response_model=RunProjectionDTO)
    def get_run_projection(
        request: Request,
        run_id: str,
        reference_run_ids: Annotated[list[str] | None, Query()] = None,
        step_m: Annotated[int, Query(ge=1, le=25)] = 1,
    ) -> RunProjectionDTO:
        proj = _get_projections(request)
        try:
            return proj.build_run_projection(
                run_id,
                reference_run_ids=reference_run_ids,
                sample_step_m=step_m,
            )
        except KeyError as exc:
            raise ApiError(404, "RUN_NOT_FOUND", str(exc)) from exc
        except ValueError as exc:
            raise ApiError(422, "COMPARABILITY_MISMATCH", str(exc)) from exc

    @router.get("/hypotheses", response_model=list[HypothesisViewDTO])
    def list_hypotheses(
        request: Request,
        comparability_key: str | None = None,
        status: str | None = None,
    ) -> list[HypothesisViewDTO]:
        store = _get_store(request)
        items = store.list_hypotheses(comparability_key=comparability_key)
        if status is not None:
            items = [h for h in items if h.status.value == status]
        return [HypothesisViewDTO.from_m1(h) for h in items]

    @router.post("/hypotheses/{hypothesis_id}/verify", response_model=HypothesisViewDTO)
    def verify_hypothesis(
        request: Request,
        hypothesis_id: str,
        body: VerifyRequestDTO,
    ) -> HypothesisViewDTO:
        store = _get_store(request)
        proj = _get_projections(request)
        try:
            updated = verify_hypothesis_on_runs(
                store,
                hypothesis_id=hypothesis_id,
                followup_run_ids=body.followup_run_ids,
            )
        except KeyError as exc:
            msg = str(exc)
            code = "HYPOTHESIS_NOT_FOUND" if "Hypothesis" in msg else "RUN_NOT_FOUND"
            raise ApiError(404, code, msg) from exc
        except ValueError as exc:
            raise ApiError(422, "COMPARABILITY_MISMATCH", str(exc)) from exc

        proj.invalidate()
        return HypothesisViewDTO.from_m1(updated)

    @router.get("/history/weaknesses", response_model=WeaknessSummaryDTO)
    def get_weakness_history(
        request: Request,
        comparability_key: str,
        player_id: str = "local_player",
    ) -> WeaknessSummaryDTO:
        proj = _get_projections(request)
        return proj.get_weakness_summary(player_id=player_id, comparability_key=comparability_key)

    @router.get("/public-sources", response_model=list[PublicSourcePolicy])
    def list_public_sources(request: Request) -> list[PublicSourcePolicy]:
        return _get_store(request).list_public_sources()

    # ------------------------------------------------------------------
    # M2-B Live Watcher Operational Controls & Telemetry Receipts
    # ------------------------------------------------------------------
    @router.get("/watcher/status", response_model=WatcherStatusDTO)
    def get_watcher_status(request: Request) -> WatcherStatusDTO:
        return _build_watcher_status(request)

    @router.post("/watcher/sources", status_code=201, response_model=WatchSourceDTO)
    def add_watch_source(
        request: Request, body: CreateWatchSourceRequest
    ) -> WatchSourceDTO:
        wstore = _get_watcher_store(request)
        resolved = normalize_path(body.root_path)
        if not resolved.exists() or not resolved.is_dir():
            raise ApiError(
                422,
                "INVALID_WATCH_PATH",
                f"Watch path must be an existing directory: {resolved}",
            )
        default_dir: Path = getattr(
            request.app.state, "openplanet_default_dir", default_openplanet_runs_dir()
        )
        is_op_default = normalize_path_str(resolved) == normalize_path_str(default_dir)
        rec = wstore.upsert_source(
            resolved,
            label=body.label,
            role=body.role,
            recursive=body.recursive,
            enabled=body.enabled,
            auto_analyze=body.auto_analyze,
            scan_existing=body.scan_existing,
            is_default_openplanet=is_op_default,
        )
        service = getattr(request.app.state, "watcher_service", None)
        if service is not None and service.is_running:
            service.trigger_rescan()
        return _source_to_dto(rec)

    @router.patch("/watcher/sources/{source_id}", response_model=WatchSourceDTO)
    def update_watch_source(
        request: Request,
        source_id: str,
        body: UpdateWatchSourceRequest,
    ) -> WatchSourceDTO:
        wstore = _get_watcher_store(request)
        try:
            rec = wstore.update_source(
                source_id,
                label=body.label,
                role=body.role,
                recursive=body.recursive,
                enabled=body.enabled,
                auto_analyze=body.auto_analyze,
                scan_existing=body.scan_existing,
            )
        except KeyError as exc:
            raise ApiError(404, "WATCH_SOURCE_NOT_FOUND", str(exc)) from exc

        service = getattr(request.app.state, "watcher_service", None)
        if service is not None and service.is_running:
            service.trigger_rescan()
        return _source_to_dto(rec)

    @router.delete("/watcher/sources/{source_id}", response_model=WatcherStatusDTO)
    def remove_watch_source(request: Request, source_id: str) -> WatcherStatusDTO:
        wstore = _get_watcher_store(request)
        try:
            wstore.delete_source(source_id)
        except KeyError as exc:
            raise ApiError(404, "WATCH_SOURCE_NOT_FOUND", str(exc)) from exc
        service = getattr(request.app.state, "watcher_service", None)
        if service is not None and service.is_running:
            service.trigger_rescan()
        return _build_watcher_status(request)

    @router.post("/watcher/pause", response_model=WatcherStatusDTO)
    def pause_watcher(request: Request) -> WatcherStatusDTO:
        mode, *_ = _resolve_watcher_mode_state(request)
        service = getattr(request.app.state, "watcher_service", None)
        if service is None or not service.is_running:
            code = "WATCHER_EXTERNAL" if mode == "external" else "WATCHER_DISABLED"
            msg = (
                "Watcher is controlled by standalone `vektor watch` process."
                if mode == "external"
                else "Embedded watcher is disabled (`--no-watch`)."
            )
            raise ApiError(409, code, msg)
        service.pause()
        return _build_watcher_status(request)

    @router.post("/watcher/resume", response_model=WatcherStatusDTO)
    def resume_watcher(request: Request) -> WatcherStatusDTO:
        mode, *_ = _resolve_watcher_mode_state(request)
        service = getattr(request.app.state, "watcher_service", None)
        if service is None or not service.is_running:
            code = "WATCHER_EXTERNAL" if mode == "external" else "WATCHER_DISABLED"
            msg = (
                "Watcher is controlled by standalone `vektor watch` process."
                if mode == "external"
                else "Embedded watcher is disabled (`--no-watch`)."
            )
            raise ApiError(409, code, msg)
        service.resume()
        return _build_watcher_status(request)

    @router.post("/watcher/rescan", response_model=RescanResponseDTO)
    def rescan_watcher(request: Request) -> RescanResponseDTO:
        mode, *_ = _resolve_watcher_mode_state(request)
        service = getattr(request.app.state, "watcher_service", None)
        if service is None or not service.is_running:
            code = "WATCHER_EXTERNAL" if mode == "external" else "WATCHER_DISABLED"
            msg = (
                "Cannot force immediate sweep while external `vektor watch` owns the watcher lock."
                if mode == "external"
                else "Embedded watcher is disabled (`--no-watch`)."
            )
            raise ApiError(409, code, msg)
        service.trigger_rescan()
        return RescanResponseDTO(triggered=True, watcher_mode="embedded")

    @router.post("/watcher/receipts/retry", response_model=RetryReceiptsResponseDTO)
    def retry_watcher_receipts(
        request: Request,
        body: RetryReceiptsRequest | None = None,
    ) -> RetryReceiptsResponseDTO:
        wstore = _get_watcher_store(request)
        mode, *_ = _resolve_watcher_mode_state(request)
        service = getattr(request.app.state, "watcher_service", None)
        targets = body.source_paths if body else None
        if service is not None and service.is_running:
            requeued = service.enqueue_retry(targets)
        else:
            requeued = wstore.reset_receipts_for_retry(targets)
        return RetryReceiptsResponseDTO(requeued_paths=requeued, watcher_mode=mode)

    @router.get("/overlay/brief", response_model=OverlayBrief)
    def get_overlay_brief(
        request: Request,
        map_uid: Annotated[str, Query(min_length=1)],
        ruleset: str = "standard_no_tas",
        comparability_key: str | None = None,
        hypothesis_id: str | None = None,
        lookahead_m: float | None = None,
    ) -> OverlayBrief:
        store = _get_store(request)
        prefs_store = _get_overlay_prefs(request)
        try:
            return compile_overlay_brief(
                store,
                map_uid=map_uid,
                ruleset=ruleset,
                prefs_store=prefs_store,
                comparability_key=comparability_key,
                hypothesis_id=hypothesis_id,
                lookahead_m=lookahead_m,
            )
        except OverlayNotFoundError as exc:
            raise ApiError(404, "OVERLAY_CONTEXT_NOT_FOUND", str(exc)) from exc
        except OverlayNoReferencesError as exc:
            raise ApiError(409, "NO_COMPARABLE_REFERENCES", str(exc)) from exc
        except OverlayValidationError as exc:
            raise ApiError(422, "OVERLAY_COMPARABILITY_MISMATCH", str(exc)) from exc

    @router.get("/overlay/prefs", response_model=OverlayPrefs)
    def get_overlay_prefs(request: Request) -> OverlayPrefs:
        return _get_overlay_prefs(request).load()

    @router.post("/overlay/pin", response_model=OverlayPrefs)
    def pin_overlay_context(
        request: Request,
        body: OverlayPinRequestDTO,
    ) -> OverlayPrefs:
        store = _get_store(request)
        generations = request.app.state.pin_generations
        with lifecycle_operation_lock(store.base_dir):
            if body.clear:
                return generations.clear_pin(body.map_uid)
            if not body.comparability_key:
                raise ApiError(
                    422, "OVERLAY_PIN_INVALID", "comparability_key is required unless clear=true.",
                )
            runs = store.list_runs(comparability_key=body.comparability_key)
            matching = [r.run_id for r in runs if r.context.map_or_seed == body.map_uid]
            if not matching:
                raise ApiError(
                    404, "OVERLAY_CONTEXT_NOT_FOUND",
                    f"No runs match map '{body.map_uid}' "
                    f"under comparability '{body.comparability_key}'.",
                )
            hidden = (
                list_excluded_run_ids(store.base_dir) | list_pending_delete_run_ids(store.base_dir)
            )
            if all(run_id in hidden for run_id in matching):
                assert_practice_runs_eligible(store.base_dir, matching)
            if body.hypothesis_id is not None:
                try:
                    hyp = store.load_hypothesis(body.hypothesis_id)
                except KeyError as exc:
                    raise ApiError(404, "HYPOTHESIS_NOT_FOUND", str(exc)) from exc
                if hyp.comparability_key != body.comparability_key:
                    raise ApiError(
                        422, "OVERLAY_PIN_INVALID",
                        f"Hypothesis '{body.hypothesis_id}' belongs to "
                        f"'{hyp.comparability_key}', not '{body.comparability_key}'.",
                    )
                assert_practice_runs_eligible(
                    store.base_dir, [*hyp.baseline_run_ids, *hyp.followup_run_ids],
                )
            return generations.pin_map(
                body.map_uid, comparability_key=body.comparability_key,
                hypothesis_id=body.hypothesis_id,
            )

    @router.get("/overlay/preview/{run_id}", response_model=OverlayPreviewDTO)
    def get_overlay_preview(
        request: Request,
        run_id: str,
        hypothesis_id: str | None = None,
        lookahead_m: float | None = None,
    ) -> OverlayPreviewDTO:
        store = _get_store(request)
        prefs_store = _get_overlay_prefs(request)
        assert_practice_runs_eligible(store.base_dir, [run_id])
        try:
            run = store.load_run(run_id)
        except KeyError as exc:
            raise ApiError(404, "RUN_NOT_FOUND", str(exc)) from exc
        try:
            brief = compile_overlay_brief(
                store,
                map_uid=run.context.map_or_seed,
                ruleset=run.context.ruleset,
                prefs_store=prefs_store,
                comparability_key=run.context.comparability_key(),
                hypothesis_id=hypothesis_id,
                lookahead_m=lookahead_m,
            )
        except OverlayNotFoundError as exc:
            raise ApiError(404, "OVERLAY_CONTEXT_NOT_FOUND", str(exc)) from exc
        except OverlayNoReferencesError as exc:
            raise ApiError(409, "NO_COMPARABLE_REFERENCES", str(exc)) from exc
        except OverlayValidationError as exc:
            raise ApiError(422, "OVERLAY_COMPARABILITY_MISMATCH", str(exc)) from exc
        for cue_id in {cue.hypothesis_id for cue in brief.cues}:
            assert_practice_runs_eligible(
                store.base_dir, sorted(hypothesis_citations(store, store.load_hypothesis(cue_id)))
            )
        frames = simulate_overlay_on_run(brief, run)
        return OverlayPreviewDTO(run_id=run_id, brief=brief, frames=frames)

    # ------------------------------------------------------------------
    # M3 Local LLM Coaching Narrator Endpoints
    # ------------------------------------------------------------------
    @router.get("/narrator/status", response_model=NarratorStatusDTO)
    def get_narrator_status(request: Request) -> NarratorStatusDTO:
        return _narrator_status_dto(_get_narrator(request))

    @router.patch("/narrator/config", response_model=NarratorStatusDTO)
    def update_narrator_config(
        request: Request,
        body: NarratorConfigUpdateDTO,
    ) -> NarratorStatusDTO:
        svc = _get_narrator(request)
        fields = body.model_dump(exclude_unset=True)
        try:
            svc.update_prefs(**fields)
        except RemoteEndpointRejectedError as exc:
            raise ApiError(422, "REMOTE_ENDPOINT_REJECTED", str(exc)) from exc
        except ValueError as exc:
            raise ApiError(422, "NARRATOR_CONFIG_INVALID", str(exc)) from exc
        return _narrator_status_dto(svc)

    @router.post("/runs/{run_id}/narrate", status_code=202, response_model=NarrationRecord)
    def narrate_run(
        request: Request,
        run_id: str,
        body: NarrateRequestDTO | None = None,
    ) -> NarrationRecord:
        svc = _get_narrator(request)
        req = body or NarrateRequestDTO()
        overrides = {
            "model": req.model,
            "base_url": req.base_url,
            "allow_remote": req.allow_remote,
        }
        try:
            rec, _created = svc.enqueue_run_debrief(
                run_id, force=req.force, overrides=overrides
            )
            return rec
        except KeyError as exc:
            raise ApiError(404, "RUN_NOT_FOUND", str(exc)) from exc
        except RunNotAnalyzedError as exc:
            raise ApiError(409, "RUN_NOT_ANALYZED", str(exc)) from exc
        except RemoteEndpointRejectedError as exc:
            raise ApiError(422, "REMOTE_ENDPOINT_REJECTED", str(exc)) from exc

    @router.get("/runs/{run_id}/narrations", response_model=list[NarrationRecord])
    def list_run_narrations(request: Request, run_id: str) -> list[NarrationRecord]:
        store = _get_store(request)
        try:
            check_narration_target(store, "run_debrief", run_id)
        except KeyError as exc:
            raise ApiError(404, "RUN_NOT_FOUND", str(exc)) from exc
        return _get_narrator(request).list_narrations("run_debrief", run_id)

    @router.post(
        "/hypotheses/{hypothesis_id}/narrate", status_code=202, response_model=NarrationRecord
    )
    def narrate_hypothesis(
        request: Request,
        hypothesis_id: str,
        body: NarrateRequestDTO | None = None,
    ) -> NarrationRecord:
        svc = _get_narrator(request)
        req = body or NarrateRequestDTO()
        overrides = {
            "model": req.model,
            "base_url": req.base_url,
            "allow_remote": req.allow_remote,
        }
        try:
            rec, _created = svc.enqueue_hypothesis_verify(
                hypothesis_id, force=req.force, overrides=overrides
            )
            return rec
        except KeyError as exc:
            raise ApiError(404, "HYPOTHESIS_NOT_FOUND", str(exc)) from exc
        except RemoteEndpointRejectedError as exc:
            raise ApiError(422, "REMOTE_ENDPOINT_REJECTED", str(exc)) from exc

    @router.get("/hypotheses/{hypothesis_id}/narrations", response_model=list[NarrationRecord])
    def list_hypothesis_narrations(
        request: Request, hypothesis_id: str
    ) -> list[NarrationRecord]:
        store = _get_store(request)
        try:
            check_narration_target(store, "hypothesis_verify", hypothesis_id)
        except KeyError as exc:
            raise ApiError(404, "HYPOTHESIS_NOT_FOUND", str(exc)) from exc
        return _get_narrator(request).list_narrations("hypothesis_verify", hypothesis_id)

    @router.get("/narrations/{narration_id}", response_model=NarrationRecord)
    def get_narration(request: Request, narration_id: str) -> NarrationRecord:
        rec = _get_narrator(request).get_narration(narration_id)
        if rec is None:
            raise ApiError(
                404, "NARRATION_NOT_FOUND", f"Narration '{narration_id}' not found."
            )
        return rec

    return router
