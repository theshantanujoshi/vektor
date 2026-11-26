"""Typer CLI entrypoint for RunLens M1."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from runlens.adapters.trackmania.public_refs import (
    TrackmaniaPublicClient,
    inspect_gbx_header,
)
from runlens.adapters.trackmania.synthetic import (
    build_synthetic_circuit_geometry,
    generate_synthetic_suite,
)
from runlens.pipeline import (
    analyze_run_against_references,
    ingest_run,
    verify_hypothesis_on_runs,
)
from runlens.storage.store import LocalRunStore

app = typer.Typer(
    name="runlens",
    help="Local-first gameplay performance attribution & coaching engine.",
    no_args_is_help=True,
)
console = Console()


@app.command()
def demo() -> None:
    """Run the deterministic M1-A synthetic closed-loop proving demonstration."""
    suite = generate_synthetic_suite()
    refs = suite["refs"]
    baseline_runs = suite["baseline_runs"]
    complied_runs = suite["complied_runs"]
    spec = suite["spec"]

    assert isinstance(refs, list)
    assert isinstance(baseline_runs, list)
    assert isinstance(complied_runs, list)
    track = build_synthetic_circuit_geometry(spec, refs)  # type: ignore[arg-type]

    with tempfile.TemporaryDirectory() as tmpdir:
        store = LocalRunStore(Path(tmpdir))
        for r in refs:
            store.save_run(r)
        for b in baseline_runs:
            store.save_run(b)

        target_run = baseline_runs[-1]
        report, hypotheses = analyze_run_against_references(
            store,
            player_run_id=target_run.run_id,
            reference_run_ids=[r.run_id for r in refs],
            track_geometry=track,
        )

        console.print(
            Panel.fit(report.summary_markdown, title="RunLens M1-A Attribution & Coaching")
        )

        # Ingest post-coaching practice runs chronologically after baseline analysis.
        for c in complied_runs:
            store.save_run(c)

        if hypotheses:
            hyp = hypotheses[0]
            verdict = verify_hypothesis_on_runs(
                store,
                hypothesis_id=hyp.hypothesis_id,
                followup_run_ids=[c.run_id for c in complied_runs],
                track_geometry=track,
            )
            ev = verdict.evaluation_summary
            table = Table(title=f"Closed-Loop Verification: {verdict.hypothesis_id}")
            table.add_column("Metric", style="cyan")
            table.add_column("Value", style="bold")
            table.add_row("Segment", verdict.segment_id)
            table.add_row("Verdict", verdict.status.value.upper())
            table.add_row(
                "Adhered Follow-up Runs", f"{ev['adhered_runs']} / {ev['followup_valid_runs']}"
            )
            table.add_row("Observed Gain", f"{ev['observed_effect_ms']} ms")
            table.add_row(
                "Baseline Noise (95%)", f"{ev['baseline_noise_95_ms']} ms ({ev['noise_source']})"
            )
            table.add_row("Min Practical Effect", f"{ev['minimum_practical_effect_ms']} ms")
            table.add_row("Required Threshold", f"{ev['required_threshold_ms']} ms")
            console.print(table)


@app.command()
def ingest(
    path: Annotated[
        Path,
        typer.Argument(exists=True, help="Telemetry JSONL/CSV/JSON file to ingest."),
    ],
    game: Annotated[str, typer.Option(help="Game adapter identifier.")] = "trackmania_2020",
    player_id: Annotated[str, typer.Option(help="Player identifier.")] = "local_player",
    reference: Annotated[
        bool, typer.Option("--ref", help="Mark this run as a reference benchmark.")
    ] = False,
    map_uid: Annotated[
        str | None, typer.Option("--map-uid", help="Override map/track UID for comparability.")
    ] = None,
    ruleset: Annotated[
        str | None, typer.Option("--ruleset", help="Override ruleset (e.g. standard_no_tas, tas).")
    ] = None,
    patch: Annotated[str | None, typer.Option("--patch", help="Override game patch tag.")] = None,
    run_id: Annotated[str | None, typer.Option("--run-id", help="Override run identifier.")] = None,
    data_dir: Annotated[Path | None, typer.Option(help="Override RUNLENS_HOME directory.")] = None,
) -> None:
    """Ingest a telemetry file into the local canonical store."""
    store = LocalRunStore(data_dir)
    overrides: dict[str, object] = {}
    if map_uid is not None:
        overrides["map_or_seed"] = map_uid
    if ruleset is not None:
        overrides["ruleset"] = ruleset
    if patch is not None:
        overrides["patch"] = patch
    run = ingest_run(
        store,
        path,
        game=game,
        player_id=player_id,
        is_reference=reference,
        context_overrides=overrides or None,
        run_id=run_id,
    )
    console.print(
        f"Ingested run [bold]{run.run_id}[/bold] "
        f"(comparability={run.context.comparability_key()}, "
        f"time={run.outcome.total_time_ms:.0f} ms, ref={run.context.is_reference})"
    )


@app.command()
def analyze(
    run_id: Annotated[str, typer.Argument(help="Target player run ID.")],
    ref: Annotated[list[str] | None, typer.Option("--ref", help="Reference run ID(s).")] = None,
    data_dir: Annotated[Path | None, typer.Option(help="Override RUNLENS_HOME directory.")] = None,
) -> None:
    """Spatially align, attribute deficits, and generate falsifiable coaching hypotheses."""
    store = LocalRunStore(data_dir)
    report, hypotheses = analyze_run_against_references(
        store,
        player_run_id=run_id,
        reference_run_ids=ref,
    )
    console.print(Panel.fit(report.summary_markdown, title=f"RunLens Report: {run_id}"))
    for hyp in hypotheses:
        console.print(f"Created hypothesis [bold]{hyp.hypothesis_id}[/bold] -> {hyp.statement}")


@app.command()
def verify(
    hypothesis_id: Annotated[str, typer.Argument(help="Hypothesis ID to test against new runs.")],
    runs: Annotated[list[str], typer.Option("--runs", help="Follow-up run ID(s).")],
    data_dir: Annotated[Path | None, typer.Option(help="Override RUNLENS_HOME directory.")] = None,
) -> None:
    """Evaluate follow-up runs to verify behavioral adherence and empirical improvement."""
    store = LocalRunStore(data_dir)
    updated = verify_hypothesis_on_runs(
        store,
        hypothesis_id=hypothesis_id,
        followup_run_ids=runs,
    )
    console.print(
        f"Hypothesis [bold]{updated.hypothesis_id}[/bold]: "
        f"[bold]{updated.status.value.upper()}[/bold] | {updated.evaluation_summary}"
    )


@app.command()
def history(
    player_id: Annotated[str, typer.Option(help="Player identifier.")] = "local_player",
    comparability_key: Annotated[
        str | None, typer.Option(help="Filter by comparability key.")
    ] = None,
    data_dir: Annotated[Path | None, typer.Option(help="Override RUNLENS_HOME directory.")] = None,
) -> None:
    """Show local run history and recurring segment weaknesses."""
    store = LocalRunStore(data_dir)
    runs = store.list_runs(comparability_key=comparability_key, player_id=player_id)
    table = Table(title=f"Local Run History ({player_id})")
    table.add_column("Run ID")
    table.add_column("Map")
    table.add_column("Comp Key")
    table.add_column("Time (ms)")
    table.add_column("Ref")
    for r in runs:
        table.add_row(
            r.run_id,
            r.context.map_or_seed,
            r.context.comparability_key(),
            f"{r.outcome.total_time_ms:.0f}",
            "yes" if r.context.is_reference else "no",
        )
    console.print(table)

    if comparability_key:
        weak = store.get_player_weakness_summary(
            player_id=player_id, comparability_key=comparability_key
        )
        if weak:
            console.print(f"Recurring attribution summary: {weak}")


@app.command("fetch-tmx")
def fetch_tmx(
    track_id: Annotated[int, typer.Argument(help="TrackmaniaExchange Track ID.")],
    replay_id: Annotated[
        int | None, typer.Option("--replay-id", help="Optional TMX Replay ID to download.")
    ] = None,
    out_dir: Annotated[
        Path | None, typer.Option("--out-dir", help="Destination directory for downloaded files.")
    ] = None,
    data_dir: Annotated[
        Path | None, typer.Option("--data-dir", help="Override RUNLENS_HOME directory.")
    ] = None,
) -> None:
    """Fetch TrackmaniaExchange map metadata and optional replay under benchmark-only policy."""
    store = LocalRunStore(data_dir)
    target_dir = out_dir or (store.base_dir / "public_refs")
    client = TrackmaniaPublicClient()
    info = client.get_map_info(track_id)

    map_uid = info.get("TrackUID") or info.get("MapUID") or f"tmx_{track_id}"
    map_name = info.get("Name") or "Unknown Map"
    console.print(f"TMX Track {track_id}: [bold]{map_name}[/bold] (uid={map_uid})")

    target_replay = replay_id or info.get("AuthorReplayID") or info.get("ReplayID")
    if target_replay is None:
        console.print("No replay ID found on TMX metadata; skipped replay download.")
        return

    artifact_path, policy = client.download_tmx_replay(
        int(target_replay), target_dir, store=store
    )
    console.print(
        f"Saved [bold]{artifact_path}[/bold] | "
        f"license={policy.license_name}, ml_training_allowed={policy.ml_training_allowed}"
    )
    try:
        gbx = inspect_gbx_header(artifact_path)
        console.print(
            f"GBX Header: class={gbx.class_id}, uid={gbx.map_uid}, "
            f"time_ms={gbx.race_time_ms}, tm2020_chunk={gbx.has_tm2020_ghost_chunk} | "
            f"{gbx.extraction_note}"
        )
    except ValueError as exc:
        console.print(f"GBX header inspection skipped: {exc}")


@app.command()
def ui(
    host: Annotated[str, typer.Option(help="Local bind host.")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="Local HTTP port.")] = 8420,
    data_dir: Annotated[
        Path | None, typer.Option("--data-dir", help="Override RUNLENS_HOME directory.")
    ] = None,
    open_browser: Annotated[
        bool, typer.Option("--open/--no-open", help="Open browser automatically on startup.")
    ] = True,
    reload: Annotated[
        bool, typer.Option("--reload", help="Enable auto-reload for API development.")
    ] = False,
) -> None:
    """Launch the local RunLens web dashboard and API server."""
    from runlens.web.server import run_ui_server

    run_ui_server(
        host=host,
        port=port,
        data_dir=data_dir,
        open_browser=open_browser,
        reload=reload,
    )
