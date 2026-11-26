"""FastAPI /api/* routes wrapping frozen M1 pipeline and M2-A read-only projections."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, Query, Request, UploadFile

from runlens.adapters.trackmania.synthetic import (
    _build_circuit_spec,
    generate_synthetic_suite,
    simulate_synthetic_run,
)
from runlens.core.schema import CanonicalRun, PublicSourcePolicy
from runlens.pipeline import (
    analyze_run_against_references,
    default_registry,
    ingest_run,
    verify_hypothesis_on_runs,
)
from runlens.storage.store import LocalRunStore
from runlens.web.dtos import (
    AnalysisResultDTO,
    AnalyzeRequestDTO,
    HealthDTO,
    HypothesisViewDTO,
    RunDetailDTO,
    RunListResponseDTO,
    RunProjectionDTO,
    RunSummaryDTO,
    SyntheticSeedRequest,
    SyntheticSeedResponseDTO,
    VerifyRequestDTO,
    WeaknessSummaryDTO,
)
from runlens.web.projections import ProjectionService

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
            except KeyError as exc:
                raise ApiError(400, "UNSUPPORTED_GAME", str(exc)) from exc
            except Exception as exc:
                raise ApiError(
                    400,
                    "INVALID_TELEMETRY",
                    f"Could not parse telemetry file '{filename}': {exc}",
                ) from exc

        proj.invalidate()
        return proj.summarize_run(saved, has_attributions=False)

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

        for run in created:
            store.save_run(run)
        proj.invalidate()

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

    return router
