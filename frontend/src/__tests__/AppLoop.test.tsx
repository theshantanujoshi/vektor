import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import type { CoachingHypothesis, RunProjectionDTO, RunSummaryDTO } from "../types/vektor";

function makeRun(id: string, isRef: boolean, totalMs: number): RunSummaryDTO {
  return {
    run_id: id,
    player_id: isRef ? "pro_1" : "local_player",
    created_at: "2026-11-26T04:00:00Z",
    comparability_key: "ck_loop",
    game: "trackmania_2020",
    map_or_seed: "tm_synth_circuit_01",
    map_name: "Synthetic Proving Circuit",
    ruleset: "standard_no_tas",
    patch: "2026-01",
    is_reference: isRef,
    total_time_ms: totalMs,
    valid_run: true,
    completed: true,
    respawn_count: 0,
    observation_count: 800,
    event_count: 10,
    decision_count: 15,
    has_attributions: true,
    public_policy: null,
  };
}

describe("App full 7-step UI loop", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("keeps keyboard focus in the mobile navigation and restores it on Escape", async () => {
    vi.stubGlobal("matchMedia", () => ({
      matches: false,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }));
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      if (input === "/api/runs") {
        return new Response(JSON.stringify({ runs: [], comparability_groups: [] }));
      }
      return new Response(null, { status: 503 });
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const user = userEvent.setup();
    render(<QueryClientProvider client={client}><App /></QueryClientProvider>);
    await screen.findByRole("button", { name: "Try sample runs" });

    const opener = screen.getByRole("button", { name: "Open navigation menu" });
    opener.focus();
    await user.keyboard("{Enter}");
    const dialog = screen.getByRole("dialog");
    const close = within(dialog).getByRole("button", { name: "Close navigation menu" });
    expect(close).toHaveFocus();

    await user.tab({ shift: true });
    expect(within(dialog).getByLabelText("Map and ruleset")).toHaveFocus();
    await user.tab();
    expect(close).toHaveFocus();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(opener).toHaveFocus();
  });

  it("seeds runs, analyzes, renders corridor + charts, and verifies follow-up runs", async () => {
    const refRun = makeRun("ref_pro_1", true, 14683);
    const baseRun = makeRun("player_base_4", false, 15483);
    const compRun = makeRun("player_complied_1", false, 14710);

    let seededBase = false;
    let seededFollowup = false;
    let analyzed = false;
    let verified = false;

    const baseHyp: CoachingHypothesis = {
      hypothesis_id: "hyp_loop_1",
      comparability_key: "ck_loop",
      segment_id: "seg_02_corner_left",
      attribution_id: "att_1",
      statement: "Reduce brake overlap <= 429 ms",
      expected_gain_ms_low: 198,
      expected_gain_ms_high: 366,
      target_predicates: [
        {
          metric_key: "brake_overlap_ms",
          operator: "le",
          target_low: 429,
          target_high: null,
          baseline_value: 810,
          unit: "ms",
        },
      ],
      recommended_drill: "Brake earlier before turn-in.",
      status: "proposed",
      baseline_run_ids: ["player_base_4"],
      followup_run_ids: [],
      track_snapshot_id: "snap_1",
      evaluation_summary: {},
      provenance: {
        source: "inferred",
        adapter_id: "vektor.hypothesis",
        adapter_version: "0.1.0",
        confidence: 0.89,
        evidence_refs: ["att_1"],
        note: null,
      },
    };

    const makeProjection = (): RunProjectionDTO => ({
      run: baseRun,
      track: {
        map_or_seed: "tm_synth_circuit_01",
        comparability_key: "ck_loop",
        total_length_m: 100,
        s_grid_m: [0, 50, 100],
        centerline_xz: [
          [0, 0],
          [0, 50],
          [10, 100],
        ],
        left_boundary_xz: [
          [9, 0],
          [9, 50],
          [19, 100],
        ],
        right_boundary_xz: [
          [-9, 0],
          [-9, 50],
          [1, 100],
        ],
        surfaces: ["asphalt", "asphalt", "dirt"],
        valid_lines: [
          {
            line_id: "line_01",
            run_ids: ["ref_pro_1"],
            points_xz: [
              [0, 0],
              [1, 50],
              [10, 100],
            ],
            speed_kmh: [100, 150, 200],
            total_time_ms: 14683,
          },
        ],
        segments: [
          {
            segment_id: "seg_01_straight",
            index: 1,
            kind: "straight",
            s_start_m: 0,
            s_end_m: 50,
            peak_curvature: 0,
            turn_direction: "none",
            dominant_surface: "asphalt",
          },
          {
            segment_id: "seg_02_corner_left",
            index: 2,
            kind: "corner",
            s_start_m: 50,
            s_end_m: 100,
            peak_curvature: 0.024,
            turn_direction: "left",
            dominant_surface: "dirt",
          },
        ],
        provenance: baseHyp.provenance,
      },
      aligned: {
        run_id: "player_base_4",
        matched_line_id: "line_01",
        s_grid_m: [0, 50, 100],
        player_xz: [
          [0, 0],
          [0.5, 50],
          [11, 100],
        ],
        cum_delta_ms: [0, 10, 800],
        speed_delta_kmh: [0, -2, -30],
        player_speed_kmh: [100, 148, 170],
        ref_speed_kmh: [100, 150, 200],
        lateral_offset_vs_track_m: [0, -0.5, 1],
        lateral_offset_vs_line_m: [0, -0.5, 1],
        pace_delta_ms_per_m: [0, 0.2, 15],
        steer: [0, 0.4, 0.8],
        throttle: [1, 0, 1],
        brake: [0, 1, 0],
        alignment_rms_error_m: 0.2,
        covered_s_max_m: 100,
        coverage_ratio: 1,
        completed_track: true,
        route_divergences: [],
      },
      segment_outcomes: [
        {
          outcome_id: "out_2",
          run_id: "player_base_4",
          segment_id: "seg_02_corner_left",
          segment_kind: "corner",
          s_start_m: 50,
          s_end_m: 100,
          elapsed_ms: 2800,
          entry_speed_kmh: 210,
          min_speed_kmh: 112,
          exit_speed_kmh: 155,
          path_length_m: 50.4,
          mean_abs_lateral_offset_m: 0.9,
          incident_count: 0,
          valid_segment: true,
          metrics: { brake_overlap_ms: 810, throttle_ratio: 0.65 },
          provenance: baseHyp.provenance,
        },
      ],
      attributions: analyzed
        ? [
            {
              attribution_id: "att_1",
              target_run_id: "player_base_4",
              reference_run_ids: ["ref_pro_1"],
              comparability_key: "ck_loop",
              segment_id: "seg_02_corner_left",
              rank: 1,
              support_label: "most_supported_explanation",
              deficit_ms_low: 396,
              deficit_ms_median: 417,
              deficit_ms_high: 431,
              onset_s_m: 45,
              onset_offset_before_segment_m: 5,
              primary_factor: "braking_profile",
              alternative_factors: [],
              sample_size_refs: 1,
              sample_size_player_history: 0,
              evidence_metrics: { carryover_ms: 0, intrinsic_ms: 417 },
              explanation_summary: "Most supported explanation (braking_profile).",
              provenance: baseHyp.provenance,
            },
          ]
        : [],
      hypotheses: analyzed
        ? [
            verified
              ? {
                  ...baseHyp,
                  status: "supported",
                  evaluation_summary: {
                    adhered_runs: 3,
                    followup_valid_runs: 3,
                    observed_effect_ms: 414.5,
                    baseline_noise_95_ms: 50.68,
                    minimum_practical_effect_ms: 25.0,
                    required_threshold_ms: 50.68,
                    noise_source: "empirical_baseline_t95",
                    exit_speed_preserved: 1.0,
                    adhered_exit_speed_kmh: 215,
                    baseline_exit_speed_kmh: 185,
                  },
                }
              : baseHyp,
          ]
        : [],
      report: analyzed
        ? {
            report_id: "rep_1",
            player_run_id: "player_base_4",
            reference_run_ids: ["ref_pro_1"],
            comparability_key: "ck_loop",
            total_deficit_ms: 800,
            attributions: [],
            hypotheses: [],
            training_plan: [],
            summary_markdown: "Total gap: +800 ms",
          }
        : null,
    });

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.startsWith("/api/health")) {
        return new Response(
          JSON.stringify({
            status: "ok",
            data_dir: "D:/tmp/vektor",
            spa_built: true,
            supported_games: ["trackmania_2020"],
          }),
          { status: 200 },
        );
      }
      if (url.startsWith("/api/watcher/status")) {
        return new Response(
          JSON.stringify({
            mode: "embedded",
            state: "running",
            owner_pid: 1234,
            revision: 1,
            last_scan_at: null,
            last_error: null,
            active_pending_count: 0,
            counts_by_status: {
              pending_settle: 0,
              ingested: 0,
              duplicate: 0,
              failed: 0,
              ignored: 0,
            },
            openplanet_default_dir: "D:/OpenplanetNext/PluginStorage/vektor/runs",
            openplanet_default_exists: false,
            openplanet_default_registered: false,
            sources: [],
            recent_receipts: [],
          }),
          { status: 200 },
        );
      }
      if (url.startsWith("/api/runs/synthetic-seed")) {
        const body = JSON.parse(String(init?.body ?? "{}"));
        if (body.scenario === "baseline_suite") {
          seededBase = true;
          return new Response(
            JSON.stringify({
              scenario: "baseline_suite",
              comparability_key: "ck_loop",
              created_runs: [refRun, baseRun],
              track_seeded: true,
            }),
            { status: 201 },
          );
        }
        seededFollowup = true;
        return new Response(
          JSON.stringify({
            scenario: "followup_complied",
            comparability_key: "ck_loop",
            created_runs: [compRun],
            track_seeded: false,
          }),
          { status: 201 },
        );
      }
      if (url.startsWith("/api/runs?")) {
        // Not hit when no key, handle /api/runs below.
      }
      if (url === "/api/runs") {
        const runsList = seededFollowup
          ? [refRun, baseRun, compRun]
          : seededBase
            ? [refRun, baseRun]
            : [];
        return new Response(
          JSON.stringify({ runs: runsList, comparability_groups: [] }),
          { status: 200 },
        );
      }
      if (url.includes("/analyze")) {
        analyzed = true;
        return new Response(
          JSON.stringify({
            report: makeProjection().report,
            attributions: makeProjection().attributions,
            hypotheses: [baseHyp],
            snapshot_id: "snap_1",
          }),
          { status: 200 },
        );
      }
      if (url.includes("/projection")) {
        return new Response(JSON.stringify(makeProjection()), { status: 200 });
      }
      if (url.includes("/verify")) {
        verified = true;
        return new Response(JSON.stringify({ ...baseHyp, status: "supported" }), { status: 200 });
      }
      if (url.startsWith("/api/history/weaknesses")) {
        return new Response(
          JSON.stringify({ player_id: "local_player", comparability_key: "ck_loop", items: [] }),
          { status: 200 },
        );
      }
      if (url.startsWith("/api/public-sources")) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={qc}>
        <App />
      </QueryClientProvider>,
    );

    await user.click(await screen.findByRole("button", { name: /Try sample runs/i }));
    await waitFor(() =>
      expect(screen.getByRole("img", { name: /2D Track corridor/i })).toBeInTheDocument(),
    );
    const map = screen.getByRole("region", { name: "2D Track Corridor and Valid Racing Lines" });
    const telemetry = screen.getByRole("region", { name: "Synchronized Spatial Telemetry" });
    expect(map.compareDocumentPosition(telemetry) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Segment times" })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Analyze Against References/i }));
    await waitFor(() => expect(screen.getByText("Most supported explanation")).toBeInTheDocument());

    await user.click(screen.getByText("Sample follow-up laps"));
    await user.click(screen.getByRole("button", { name: /Practice: Complied/i }));
    await waitFor(() => expect(screen.getByText(/1 selected/i)).toBeInTheDocument());

    await user.click(screen.getByRole("button", { name: /Verify Hypothesis/i }));
    await waitFor(() => expect(screen.getByText("SUPPORTED")).toBeInTheDocument());

    // Exercise telemetry view mode switching and expandable upload drawer.
    await user.click(screen.getByRole("button", { name: /^Speed$/ }));
    expect(screen.getByRole("button", { name: /^Speed$/ })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await user.click(screen.getByRole("button", { name: /^All$/ }));

    await user.click(screen.getByRole("button", { name: /Import a capture/i }));
    expect(screen.getByLabelText(/Telemetry file/i)).toBeInTheDocument();

    // Exercise sidebar view isolation and return to overview.
    await user.click(screen.getByRole("button", { name: /^Hypotheses/i }));
    expect(screen.getByText("Back to lap review")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Back to lap review" }));
    expect(screen.getByRole("img", { name: /2D Track corridor/i })).toBeInTheDocument();
  });
});
