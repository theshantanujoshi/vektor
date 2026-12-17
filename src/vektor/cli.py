"""Typer CLI entrypoint for vektor M1."""

from __future__ import annotations

import os
import signal
import tempfile
import time
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from vektor.adapters.trackmania.public_refs import (
    TrackmaniaPublicClient,
    inspect_gbx_header,
)
from vektor.adapters.trackmania.synthetic import (
    build_synthetic_circuit_geometry,
    generate_synthetic_suite,
)
from vektor.narrator import (
    LocalOpenAIClient,
    NarrationRecord,
    NarratorPrefsStore,
    NarratorStore,
    RemoteEndpointRejectedError,
    RunNotAnalyzedError,
)
from vektor.overlay import (
    DataSenderClient,
    DataSenderConfig,
    DataSenderSession,
    LiveHudSnapshot,
    OverlayNoReferencesError,
    OverlayNotFoundError,
    OverlayPrefsStore,
    OverlayValidationError,
    Win32OverlayHud,
    compile_overlay_brief,
    simulate_overlay_on_run,
)
from vektor.pipeline import (
    RunExcludedError,
    analyze_run_against_references,
    ingest_run,
    verify_hypothesis_on_runs,
)
from vektor.practice.cli import register_practice_commands, verify_staged_cli
from vektor.practice.fingerprint import DeletedRunTombstoneError
from vektor.practice.narration import PracticeNarratorService
from vektor.practice.service import PracticeService
from vektor.practice.tombstones import (
    RunLifecycleEligibilityError,
    RunPendingDeletionError,
    TombstoneReadinessError,
)
from vektor.storage.store import LocalRunStore
from vektor.watcher.db import (
    WatcherStore,
    WatchRole,
    configure_wal_sqlite,
    default_openplanet_runs_dir,
    normalize_path,
)
from vektor.watcher.locking import WatcherLock
from vektor.watcher.service import TelemetryWatcherService

app = typer.Typer(
    name="vektor",
    help="Local-first gameplay performance attribution & coaching engine.",
    no_args_is_help=True,
)
overlay_app = typer.Typer(
    name="overlay",
    help="Compile M2-C overlay briefs and simulate HUD feedback on stored runs.",
    no_args_is_help=True,
)
narrate_app = typer.Typer(
    name="narrate",
    help="Generate local LLM coaching debriefs and verification explanations (M3).",
    no_args_is_help=True,
)
app.add_typer(overlay_app, name="overlay")
app.add_typer(narrate_app, name="narrate")
register_practice_commands(app)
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
            Panel.fit(report.summary_markdown, title="vektor M1-A Attribution & Coaching")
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
    data_dir: Annotated[Path | None, typer.Option(help="Override VEKTOR_HOME directory.")] = None,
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
    try:
        run = ingest_run(
            store,
            path,
            game=game,
            player_id=player_id,
            is_reference=reference,
            context_overrides=overrides or None,
            run_id=run_id,
        )
        PracticeService(base_dir=store.base_dir, run_store=store).record_ingested_run(run.run_id)
    except (DeletedRunTombstoneError, RunPendingDeletionError, TombstoneReadinessError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    console.print(
        f"Ingested run [bold]{run.run_id}[/bold] "
        f"(comparability={run.context.comparability_key()}, "
        f"time={run.outcome.total_time_ms:.0f} ms, ref={run.context.is_reference})"
    )


@app.command()
def analyze(
    run_id: Annotated[str, typer.Argument(help="Target player run ID.")],
    ref: Annotated[list[str] | None, typer.Option("--ref", help="Reference run ID(s).")] = None,
    data_dir: Annotated[Path | None, typer.Option(help="Override VEKTOR_HOME directory.")] = None,
) -> None:
    """Spatially align, attribute deficits, and generate falsifiable coaching hypotheses."""
    store = LocalRunStore(data_dir)
    try:
        report, hypotheses = analyze_run_against_references(
            store,
            player_run_id=run_id,
            reference_run_ids=ref,
        )
    except (RunExcludedError, RunPendingDeletionError, RunLifecycleEligibilityError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    console.print(Panel.fit(report.summary_markdown, title=f"vektor Report: {run_id}"))
    for hyp in hypotheses:
        console.print(f"Created hypothesis [bold]{hyp.hypothesis_id}[/bold] -> {hyp.statement}")


@app.command()
def verify(
    hypothesis_id: Annotated[str, typer.Argument(help="Hypothesis ID to test against new runs.")],
    runs: Annotated[list[str] | None, typer.Option("--runs", help="Follow-up run ID(s).")] = None,
    data_dir: Annotated[Path | None, typer.Option(help="Override VEKTOR_HOME directory.")] = None,
    staged: Annotated[
        bool, typer.Option("--staged", help="Use the staged practice cohort.")
    ] = False,
    only_session: Annotated[
        str | None, typer.Option(help="Limit staged runs to this session.")
    ] = None,
) -> None:
    """Evaluate follow-up runs to verify behavioral adherence and empirical improvement."""
    if only_session and not staged:
        raise typer.BadParameter("--only-session requires --staged.")
    if staged:
        if runs:
            raise typer.BadParameter("Choose either --staged or --runs.")
        verify_staged_cli(hypothesis_id, data_dir, only_session_id=only_session)
        return
    if not runs:
        raise typer.BadParameter("Provide --runs or --staged.")
    store = LocalRunStore(data_dir)
    try:
        updated = verify_hypothesis_on_runs(
            store,
            hypothesis_id=hypothesis_id,
            followup_run_ids=runs,
        )
    except (RunExcludedError, RunPendingDeletionError, RunLifecycleEligibilityError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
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
    data_dir: Annotated[Path | None, typer.Option(help="Override VEKTOR_HOME directory.")] = None,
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
        Path | None, typer.Option("--data-dir", help="Override VEKTOR_HOME directory.")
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
def watch(
    watch_dir: Annotated[
        list[Path] | None,
        typer.Option("--watch-dir", help="Directory to watch (repeatable)."),
    ] = None,
    role: Annotated[
        str,
        typer.Option(
            "--role",
            help="Classification role for registered --watch-dir: auto|player|reference.",
        ),
    ] = "auto",
    auto_analyze: Annotated[
        bool,
        typer.Option(
            "--auto-analyze/--no-auto-analyze",
            help="Analyze newly ingested player runs when comparable references exist.",
        ),
    ] = False,
    scan_existing: Annotated[
        bool,
        typer.Option(
            "--scan-existing/--new-only",
            help="Ingest existing unsettled files at startup vs wait for new writes.",
        ),
    ] = True,
    recursive: Annotated[
        bool,
        typer.Option(
            "--recursive/--no-recursive",
            help="Recursively watch subdirectories (recommended for Openplanet runs/).",
        ),
    ] = True,
    once: Annotated[
        bool,
        typer.Option("--once", help="Run a single reconciliation + settle pass and exit."),
    ] = False,
    settle_seconds: Annotated[
        float,
        typer.Option(
            "--settle-seconds",
            help="Quiet debounce window in seconds before ingesting modified files.",
        ),
    ] = 1.75,
    data_dir: Annotated[
        Path | None, typer.Option("--data-dir", help="Override VEKTOR_HOME directory.")
    ] = None,
) -> None:
    """Run the standalone telemetry folder watcher enforcing M2-B readiness & receipts."""
    if role not in ("auto", "player", "reference"):
        console.print(f"[red]Invalid role '{role}'. Expected auto, player, or reference.[/red]")
        raise typer.Exit(code=2)
    typed_role: WatchRole = role  # type: ignore[assignment]

    store = LocalRunStore(data_dir)
    configure_wal_sqlite(store.db_path)
    wstore = WatcherStore(store.base_dir)

    if watch_dir:
        for raw_dir in watch_dir:
            resolved = normalize_path(raw_dir)
            if not resolved.exists() or not resolved.is_dir():
                console.print(f"[red]Watch path is not an existing directory:[/red] {resolved}")
                raise typer.Exit(code=2)
            wstore.upsert_source(
                resolved,
                role=typed_role,
                recursive=recursive,
                enabled=True,
                auto_analyze=auto_analyze,
                scan_existing=scan_existing,
            )
    else:
        wstore.ensure_openplanet_default_source()

    lock = WatcherLock(store.base_dir / "watcher.lock", mode="external")
    if not lock.acquire():
        owner = WatcherLock.inspect_owner(lock.lock_path)
        owner_desc = f"PID {owner.pid} ({owner.mode})" if owner is not None else "another process"
        console.print(
            f"[red]Watcher lock is already held by {owner_desc}.[/red] "
            "Stop the active watcher (`vektor ui` or another `vektor watch`) first."
        )
        raise typer.Exit(code=1)

    try:
        practice = PracticeService(base_dir=store.base_dir, run_store=store, watcher_store=wstore)
        service = TelemetryWatcherService(
            run_store=store,
            watcher_store=wstore,
            owner_mode="external",
            settle_seconds=settle_seconds,
            scan_existing_default=scan_existing,
            on_ingested=practice.record_ingested_run,
            on_stopped=lock.release,
        )
        if once:
            counts = service.run_once(wait_for_settle=True)
            console.print(
                f"Watcher pass complete ({store.base_dir}): "
                f"ingested={counts['ingested']}, duplicate={counts['duplicate']}, "
                f"ignored={counts['ignored']}, failed={counts['failed']}, "
                f"pending={counts['pending']}"
            )
            return

        sources = wstore.list_sources(enabled_only=True)
        console.print(
            f"Watching {len(sources)} source(s) (PID={os.getpid()}, data_dir={store.base_dir}). "
            "Press Ctrl+C to stop."
        )
        for src in sources:
            console.print(
                f"  • {src.root_path} [dim](role={src.role}, auto_analyze={src.auto_analyze})[/dim]"
            )

        stop_requested = False

        def _handle_sig(_signum: int, _frame: object) -> None:
            nonlocal stop_requested
            stop_requested = True

        prev_int = signal.getsignal(signal.SIGINT)
        prev_term = signal.getsignal(signal.SIGTERM) if hasattr(signal, "SIGTERM") else None
        signal.signal(signal.SIGINT, _handle_sig)
        if hasattr(signal, "SIGTERM"):
            signal.signal(signal.SIGTERM, _handle_sig)

        service.start()
        try:
            while not stop_requested and service.is_running:
                time.sleep(0.3)
        except KeyboardInterrupt:
            pass
        finally:
            signal.signal(signal.SIGINT, prev_int)
            if prev_term is not None and hasattr(signal, "SIGTERM"):
                signal.signal(signal.SIGTERM, prev_term)
            service.stop()
    finally:
        if "service" not in locals() or not service.is_running:
            lock.release()


@app.command()
def ui(
    host: Annotated[str, typer.Option(help="Local bind host.")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="Local HTTP port.")] = 8420,
    data_dir: Annotated[
        Path | None, typer.Option("--data-dir", help="Override VEKTOR_HOME directory.")
    ] = None,
    open_browser: Annotated[
        bool, typer.Option("--open/--no-open", help="Open browser automatically on startup.")
    ] = True,
    reload: Annotated[
        bool, typer.Option("--reload", help="Enable auto-reload for API development.")
    ] = False,
    watch_enabled: Annotated[
        bool,
        typer.Option("--watch/--no-watch", help="Run embedded folder watcher inside `vektor ui`."),
    ] = True,
    scan_existing: Annotated[
        bool,
        typer.Option(
            "--scan-existing/--new-only",
            help="Scan pre-existing unsettled files at startup.",
        ),
    ] = True,
) -> None:
    """Launch the local vektor web dashboard and API server."""
    from vektor.web.server import run_ui_server

    run_ui_server(
        host=host,
        port=port,
        data_dir=data_dir,
        open_browser=open_browser,
        reload=reload,
        enable_watcher=watch_enabled,
        watcher_scan_existing=scan_existing,
    )


@overlay_app.command("brief")
def overlay_brief(
    map_uid: Annotated[str, typer.Option("--map-uid", help="Trackmania map UID or map seed.")],
    ruleset: Annotated[str, typer.Option("--ruleset", help="Ruleset isolation key.")] = (
        "standard_no_tas"
    ),
    comparability_key: Annotated[
        str | None, typer.Option("--comparability-key", help="Explicit comparability context.")
    ] = None,
    hypothesis_id: Annotated[
        str | None, typer.Option("--hypothesis-id", help="Override primary cue hypothesis ID.")
    ] = None,
    json_output: Annotated[
        bool, typer.Option("--json", help="Emit raw JSON brief instead of Rich summary.")
    ] = False,
    data_dir: Annotated[
        Path | None, typer.Option("--data-dir", help="Override VEKTOR_HOME directory.")
    ] = None,
) -> None:
    """Compile a read-only M2-C overlay brief for (map_uid, ruleset)."""
    store = LocalRunStore(data_dir)
    prefs = OverlayPrefsStore(store.base_dir)
    try:
        brief = compile_overlay_brief(
            store,
            map_uid=map_uid,
            ruleset=ruleset,
            prefs_store=prefs,
            comparability_key=comparability_key,
            hypothesis_id=hypothesis_id,
        )
    except (OverlayNotFoundError, OverlayNoReferencesError, OverlayValidationError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(brief.model_dump_json(indent=2))
        return

    console.print(
        Panel.fit(
            f"[bold]Map:[/bold] {brief.map_name or brief.map_uid} ({brief.map_uid})\n"
            f"[bold]Comparability:[/bold] {brief.comparability_key}\n"
            f"[bold]Reference Line:[/bold] {brief.matched_line_id} "
            f"({brief.ref_total_time_ms:.1f} ms across {brief.valid_line_count} line(s), "
            f"{len(brief.track_points)} stations / {brief.total_length_m:.1f} m)\n"
            f"[bold]Pinned Hypothesis:[/bold] {brief.pinned_hypothesis_id or 'auto'}",
            title=f"vektor Overlay Brief ({brief.brief_version})",
        )
    )
    if not brief.cues:
        console.print("[dim]No active PROPOSED/TESTING hypotheses — delta/line HUD only.[/dim]")
        return
    tbl = Table(title="Prioritized Overlay Cues")
    tbl.add_column("Priority", justify="right")
    tbl.add_column("Segment")
    tbl.add_column("Trigger (m)")
    tbl.add_column("Drill")
    tbl.add_column("Predicates")
    for cue in brief.cues:
        tbl.add_row(
            str(cue.priority),
            cue.segment_id,
            f"{cue.cue_start_m:.0f} -> {cue.s_end_m:.0f}",
            cue.short_drill,
            ", ".join(f"{p.metric_key} {p.operator} {p.target_low:g}" for p in cue.predicates),
        )
    console.print(tbl)


@overlay_app.command("preview")
def overlay_preview(
    run_id: Annotated[str, typer.Option("--run-id", help="Stored run ID to replay through HUD.")],
    hypothesis_id: Annotated[
        str | None, typer.Option("--hypothesis-id", help="Override primary cue hypothesis ID.")
    ] = None,
    json_output: Annotated[
        bool, typer.Option("--json", help="Emit full OverlayPreviewDTO JSON.")
    ] = False,
    data_dir: Annotated[
        Path | None, typer.Option("--data-dir", help="Override VEKTOR_HOME directory.")
    ] = None,
) -> None:
    """Replay a recorded run offline through the deterministic Python overlay HUD."""
    store = LocalRunStore(data_dir)
    prefs = OverlayPrefsStore(store.base_dir)
    try:
        run = store.load_run(run_id)
        brief = compile_overlay_brief(
            store,
            map_uid=run.context.map_or_seed,
            ruleset=run.context.ruleset,
            prefs_store=prefs,
            comparability_key=run.context.comparability_key(),
            hypothesis_id=hypothesis_id,
        )
    except (
        KeyError,
        OverlayNotFoundError,
        OverlayNoReferencesError,
        OverlayValidationError,
    ) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    frames = simulate_overlay_on_run(brief, run)
    if json_output:
        import json

        typer.echo(
            json.dumps(
                {
                    "run_id": run_id,
                    "brief": brief.model_dump(mode="json"),
                    "frames": [f.model_dump(mode="json") for f in frames],
                },
                indent=2,
            )
        )
        return

    flashes: dict[str, tuple[str, str, str]] = {}
    respawns = frames[-1].respawn_resets if frames else 0
    for fr in frames:
        if fr.flash is not None and fr.flash.hypothesis_id not in flashes:
            flashes[fr.flash.hypothesis_id] = (
                fr.flash.segment_id,
                fr.flash.verdict,
                fr.flash.headline,
            )
    console.print(
        Panel.fit(
            f"[bold]Run:[/bold] {run_id} ({len(frames)} frames, {respawns} respawn reset(s))\n"
            f"[bold]Brief Version:[/bold] {brief.brief_version} ({len(brief.cues)} cue(s))",
            title="vektor Overlay Offline Replay",
        )
    )
    if flashes:
        tbl = Table(title="Triggered Post-Segment Flashes")
        tbl.add_column("Segment")
        tbl.add_column("Verdict")
        tbl.add_column("Headline")
        for seg_id, verdict, headline in flashes.values():
            tbl.add_row(seg_id, verdict.upper(), headline)
        console.print(tbl)
    else:
        console.print("[dim]No post-segment feedback flashes fired during replay.[/dim]")


@overlay_app.command("live")
def overlay_live(
    host: Annotated[str, typer.Option(help="Openplanet DataSender TCP host.")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="Openplanet DataSender TCP port.")] = 28765,
    map_uid: Annotated[
        str | None,
        typer.Option("--map-uid", help="Fallback map UID if MLFeedRaceData is not installed."),
    ] = None,
    ruleset: Annotated[str, typer.Option("--ruleset", help="Ruleset isolation key.")] = (
        "standard_no_tas"
    ),
    capture: Annotated[
        bool,
        typer.Option("--capture/--no-capture", help="Record 60 Hz JSONL runs automatically."),
    ] = True,
    capture_dir: Annotated[
        Path | None,
        typer.Option("--capture-dir", help="Override capture directory (defaults to Openplanet)."),
    ] = None,
    hud: Annotated[
        bool,
        typer.Option("--hud/--no-hud", help="Display click-through Windows topmost HUD."),
    ] = True,
    duration: Annotated[
        float | None,
        typer.Option("--duration", help="Optional max seconds to run before clean exit."),
    ] = None,
    data_dir: Annotated[
        Path | None, typer.Option("--data-dir", help="Override VEKTOR_HOME directory.")
    ] = None,
) -> None:
    """Stream live Trackmania telemetry via DataSender (Regular mode) into Vektor."""
    store = LocalRunStore(data_dir)
    prefs = OverlayPrefsStore(store.base_dir)
    resolved_capture_dir = capture_dir or default_openplanet_runs_dir()
    if capture:
        resolved_capture_dir.mkdir(parents=True, exist_ok=True)
        if resolved_capture_dir == default_openplanet_runs_dir():
            WatcherStore(store.base_dir).ensure_openplanet_default_source(resolved_capture_dir)
    cfg = DataSenderConfig(
        host=host,
        port=port,
        map_uid_fallback=map_uid,
        ruleset=ruleset,
        auto_capture=capture,
        capture_dir=resolved_capture_dir,
    )
    session = DataSenderSession(store, prefs, config=cfg)

    hud_win: Win32OverlayHud | None = Win32OverlayHud() if hud else None
    if hud_win is not None:
        hud_win.start()

    last_log_at = 0.0
    warned_no_mlfeed = False
    stop_requested = False

    def _on_sig(_signum: int, _frame: object) -> None:
        nonlocal stop_requested
        stop_requested = True

    prev_int = signal.getsignal(signal.SIGINT)
    prev_term = signal.getsignal(signal.SIGTERM) if hasattr(signal, "SIGTERM") else None
    signal.signal(signal.SIGINT, _on_sig)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _on_sig)

    def _handle_snapshot(snap: LiveHudSnapshot) -> None:
        nonlocal last_log_at, warned_no_mlfeed
        if hud_win is not None:
            hud_win.update(snap)
        if not snap.mlfeed_available and not warned_no_mlfeed and not map_uid:
            warned_no_mlfeed = True
            console.print(
                "[yellow]MLFeedRaceData unavailable:[/yellow] install MLHook + MLFeedRaceData "
                "in PlugIn Manager or pass --map-uid <uid> for map identification."
            )
        now = time.monotonic()
        if now - last_log_at >= 1.5:
            last_log_at = now
            state = snap.frame.mode if snap.frame else ("vehicle" if snap.has_vehicle else "idle")
            console.print(
                f"[dim][{state}][/dim] map={snap.map_uid or '-'} "
                f"brief={snap.brief_status} speed={snap.speed_kmh:.1f} km/h "
                f"samples={snap.recording_samples}"
            )

    console.print(
        f"Connecting to Openplanet DataSender at {host}:{port} "
        f"(capture_dir={resolved_capture_dir}, hud={'on' if hud_win else 'off'}). "
        "Press Ctrl+C to stop."
    )
    client = DataSenderClient(
        session,
        on_snapshot=_handle_snapshot,
        stop_check=lambda: stop_requested,
    )
    try:
        client.run(duration_s=duration)
    except KeyboardInterrupt:
        pass
    finally:
        signal.signal(signal.SIGINT, prev_int)
        if prev_term is not None and hasattr(signal, "SIGTERM"):
            signal.signal(signal.SIGTERM, prev_term)
        if hud_win is not None:
            hud_win.close()


def _build_cli_narrator_service(data_dir: Path | None) -> PracticeNarratorService:
    store = LocalRunStore(data_dir)
    return PracticeNarratorService(
        run_store=store,
        narrator_store=NarratorStore(store.base_dir),
        prefs_store=NarratorPrefsStore(store.base_dir),
        client=LocalOpenAIClient(),
    )


def _emit_narration_result(
    rec: NarrationRecord,
    *,
    json_output: bool,
    background_worker_active: bool | None = None,
) -> None:
    if json_output:
        payload = rec.model_dump(mode="json")
        if background_worker_active is not None:
            payload["background_worker_active"] = background_worker_active
        import json

        typer.echo(json.dumps(payload, indent=2))
        return

    lat = f" ({rec.latency_ms:.0f} ms)" if rec.latency_ms is not None else ""
    stale_tag = " [yellow]STALE[/yellow]" if rec.is_stale else ""
    console.print(
        Panel.fit(
            rec.rendered_markdown or rec.deterministic_markdown,
            title=f"vektor Narrator [{rec.status.upper()}]{lat} · {rec.model_id}{stale_tag}",
        )
    )
    if rec.status == "queued" and background_worker_active is False:
        console.print(
            "[yellow]Notice (M3-CLI-01):[/yellow] Job queued in narrator.db; no persistent "
            "worker (`vektor ui`) is active, so it will not run in the background after exit."
        )
    if rec.error_message:
        console.print(f"[dim]{rec.error_code}: {rec.error_message}[/dim]")


def _run_narrate_target(
    *,
    scope: str,
    target_id: str,
    model: str | None,
    base_url: str | None,
    allow_remote: bool | None,
    timeout: float | None,
    force: bool,
    wait: bool,
    json_output: bool,
    data_dir: Path | None,
) -> None:
    svc = _build_cli_narrator_service(data_dir)
    overrides = {
        "model": model,
        "base_url": base_url,
        "allow_remote": allow_remote,
        "timeout_s": timeout,
    }
    try:
        if not wait:
            rec, _created, bg_active = svc.enqueue_with_worker_info(
                scope=scope,  # type: ignore[arg-type]
                target_id=target_id,
                force=force,
                overrides=overrides,
            )
            _emit_narration_result(
                rec, json_output=json_output, background_worker_active=bg_active
            )
            return
        rec = svc.narrate_sync(
            scope=scope,  # type: ignore[arg-type]
            target_id=target_id,
            force=force,
            overrides=overrides,
            timeout_s=timeout,
        )
    except (
        KeyError, RunNotAnalyzedError, RemoteEndpointRejectedError, TimeoutError,
        RunExcludedError, RunPendingDeletionError, RunLifecycleEligibilityError,
    ) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    _emit_narration_result(rec, json_output=json_output)


@narrate_app.command("run")
def narrate_run_cmd(
    run_id: Annotated[str, typer.Argument(help="Analyzed player run ID to narrate.")],
    model: Annotated[
        str | None, typer.Option("--model", help="Override local LLM model ID.")
    ] = None,
    base_url: Annotated[
        str | None, typer.Option("--base-url", help="Override OpenAI-compatible base URL.")
    ] = None,
    allow_remote: Annotated[
        bool | None,
        typer.Option("--allow-remote/--loopback-only", help="Permit non-loopback endpoint."),
    ] = None,
    timeout: Annotated[
        float | None, typer.Option("--timeout", help="Request timeout in seconds.")
    ] = None,
    force: Annotated[
        bool, typer.Option("--force", help="Ignore ready cache hit and regenerate.")
    ] = False,
    wait: Annotated[
        bool,
        typer.Option(
            "--wait/--no-wait",
            help="Wait via temporary worker if needed (M3-CLI-01); --no-wait enqueues only.",
        ),
    ] = True,
    json_output: Annotated[
        bool, typer.Option("--json", help="Emit JSON output instead of Rich formatting.")
    ] = False,
    data_dir: Annotated[
        Path | None, typer.Option("--data-dir", help="Override VEKTOR_HOME directory.")
    ] = None,
) -> None:
    """Generate a grounded post-run coaching debrief for an analyzed run."""
    _run_narrate_target(
        scope="run_debrief",
        target_id=run_id,
        model=model,
        base_url=base_url,
        allow_remote=allow_remote,
        timeout=timeout,
        force=force,
        wait=wait,
        json_output=json_output,
        data_dir=data_dir,
    )


@narrate_app.command("hypothesis")
def narrate_hypothesis_cmd(
    hypothesis_id: Annotated[str, typer.Argument(help="Hypothesis ID to explain.")],
    model: Annotated[
        str | None, typer.Option("--model", help="Override local LLM model ID.")
    ] = None,
    base_url: Annotated[
        str | None, typer.Option("--base-url", help="Override OpenAI-compatible base URL.")
    ] = None,
    allow_remote: Annotated[
        bool | None,
        typer.Option("--allow-remote/--loopback-only", help="Permit non-loopback endpoint."),
    ] = None,
    timeout: Annotated[
        float | None, typer.Option("--timeout", help="Request timeout in seconds.")
    ] = None,
    force: Annotated[
        bool, typer.Option("--force", help="Ignore ready cache hit and regenerate.")
    ] = False,
    wait: Annotated[
        bool,
        typer.Option(
            "--wait/--no-wait",
            help="Wait via temporary worker if needed (M3-CLI-01); --no-wait enqueues only.",
        ),
    ] = True,
    json_output: Annotated[
        bool, typer.Option("--json", help="Emit JSON output instead of Rich formatting.")
    ] = False,
    data_dir: Annotated[
        Path | None, typer.Option("--data-dir", help="Override VEKTOR_HOME directory.")
    ] = None,
) -> None:
    """Explain a hypothesis or empirical verification outcome using local LLM narration."""
    _run_narrate_target(
        scope="hypothesis_verify",
        target_id=hypothesis_id,
        model=model,
        base_url=base_url,
        allow_remote=allow_remote,
        timeout=timeout,
        force=force,
        wait=wait,
        json_output=json_output,
        data_dir=data_dir,
    )


@narrate_app.command("status")
def narrate_status_cmd(
    narration_id: Annotated[
        str | None, typer.Argument(help="Optional narration ID to inspect.")
    ] = None,
    json_output: Annotated[
        bool, typer.Option("--json", help="Emit JSON output instead of Rich table.")
    ] = False,
    data_dir: Annotated[
        Path | None, typer.Option("--data-dir", help="Override VEKTOR_HOME directory.")
    ] = None,
) -> None:
    """Inspect a persisted narration job or show active worker/recent jobs summary."""
    svc = _build_cli_narrator_service(data_dir)
    if narration_id is not None:
        rec = svc.get_narration(narration_id)
        if rec is None:
            console.print(f"[red]Narration '{narration_id}' not found.[/red]")
            raise typer.Exit(code=1)
        _emit_narration_result(rec, json_output=json_output)
        return

    probe, queued, running, active = svc.get_status()
    recent = svc.narrator_store.list_recent(limit=10)
    if json_output:
        import json

        typer.echo(
            json.dumps(
                {
                    "status": {
                        **probe.model_dump(mode="json"),
                        "queued_count": queued,
                        "running_count": running,
                        "worker_active": active,
                    },
                    "recent": [r.model_dump(mode="json") for r in recent],
                },
                indent=2,
            )
        )
        return

    console.print(
        Panel.fit(
            f"[bold]Endpoint:[/bold] {probe.base_url} "
            f"(reachable={probe.endpoint_reachable})\n"
            f"[bold]Model:[/bold] {probe.model_id or 'unset'} "
            f"(available={probe.model_available}, state={probe.status_code})\n"
            f"[bold]Worker:[/bold] {'active' if active else 'idle'} "
            f"(queued={queued}, running={running})",
            title="vektor M3 Narrator Status",
        )
    )
    if recent:
        tbl = Table(title="Recent Narrations")
        tbl.add_column("ID")
        tbl.add_column("Scope")
        tbl.add_column("Target")
        tbl.add_column("Status")
        tbl.add_column("Model")
        for r in recent:
            tbl.add_row(r.narration_id, r.scope, r.target_id, r.status, r.model_id)
        console.print(tbl)


@narrate_app.command("check")
def narrate_check_cmd(
    model: Annotated[
        str | None, typer.Option("--model", help="Override local LLM model ID.")
    ] = None,
    base_url: Annotated[
        str | None, typer.Option("--base-url", help="Override OpenAI-compatible base URL.")
    ] = None,
    allow_remote: Annotated[
        bool | None,
        typer.Option("--allow-remote/--loopback-only", help="Permit non-loopback endpoint."),
    ] = None,
    json_output: Annotated[
        bool, typer.Option("--json", help="Emit raw JSON status output.")
    ] = False,
    data_dir: Annotated[
        Path | None, typer.Option("--data-dir", help="Override VEKTOR_HOME directory.")
    ] = None,
) -> None:
    """Probe loopback /v1/models availability and verify privacy guard configuration."""
    svc = _build_cli_narrator_service(data_dir)
    probe, queued, running, active = svc.get_status(
        overrides={"model": model, "base_url": base_url, "allow_remote": allow_remote}
    )
    if json_output:
        import json

        typer.echo(
            json.dumps(
                {
                    **probe.model_dump(mode="json"),
                    "queued_count": queued,
                    "running_count": running,
                    "worker_active": active,
                },
                indent=2,
            )
        )
        return
    console.print(
        Panel.fit(
            f"[bold]Status:[/bold] {probe.status_code}\n"
            f"[bold]Endpoint:[/bold] {probe.base_url} "
            f"(allow_remote={probe.allow_remote})\n"
            f"[bold]Model:[/bold] {probe.model_id or 'unset'}\n"
            f"[bold]Available Models:[/bold] "
            f"{', '.join(probe.available_models) if probe.available_models else 'none'}\n"
            f"[bold]Detail:[/bold] {probe.detail}",
            title="vektor Narrator Check",
        )
    )
