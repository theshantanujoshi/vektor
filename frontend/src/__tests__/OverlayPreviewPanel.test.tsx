import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import type { OverlayBrief, OverlayFrameState, OverlayPrefs, RunSummaryDTO } from "../types/vektor";

const DEMO_RUN: RunSummaryDTO = {
  run_id: "player_ov_1",
  player_id: "local_player",
  created_at: "2026-11-26T12:00:00Z",
  comparability_key: "ck_ov",
  game: "trackmania_2020",
  map_or_seed: "tm_synth_circuit_01",
  map_name: "Synthetic Proving Circuit",
  ruleset: "standard_no_tas",
  patch: "2026-01",
  is_reference: false,
  total_time_ms: 15200,
  valid_run: true,
  completed: true,
  respawn_count: 0,
  observation_count: 3,
  event_count: 2,
  decision_count: 4,
  has_attributions: true,
  public_policy: null,
};

const DEMO_BRIEF: OverlayBrief = {
  brief_version: "abcd1234",
  generated_at: "2026-11-26T12:00:00Z",
  map_uid: "tm_synth_circuit_01",
  map_name: "Synthetic Proving Circuit",
  ruleset: "standard_no_tas",
  comparability_key: "ck_ov",
  total_length_m: 820,
  sample_step_m: 2,
  matched_line_id: "line_01",
  valid_line_count: 1,
  ref_total_time_ms: 14683,
  lookahead_m: 120,
  flash_duration_s: 2.5,
  respawn_deviation_m: 25,
  pinned_hypothesis_id: null,
  track_points: [
    {
      s_m: 0,
      x: 0,
      y: 0,
      z: 0,
      nx: 1,
      nz: 0,
      corridor_half_width_m: 9,
      ref_t_ms: 0,
      ref_speed_kmh: 65,
      ref_x: 0,
      ref_z: 0,
      ref_lateral_offset_m: 0,
    },
    {
      s_m: 100,
      x: 0,
      y: 0,
      z: 100,
      nx: 1,
      nz: 0,
      corridor_half_width_m: 9,
      ref_t_ms: 2100,
      ref_speed_kmh: 180,
      ref_x: 0,
      ref_z: 100,
      ref_lateral_offset_m: 0,
    },
  ],
  segments: [
    {
      segment_id: "seg_02_corner_left",
      index: 2,
      kind: "corner",
      s_start_m: 200,
      s_end_m: 345,
      ref_elapsed_ms: 2800,
      dominant_surface: "asphalt",
    },
  ],
  cues: [
    {
      hypothesis_id: "hyp_ov_1",
      attribution_id: "att_ov_1",
      priority: 1,
      segment_id: "seg_02_corner_left",
      s_start_m: 200,
      s_end_m: 345,
      onset_s_m: 190,
      cue_start_m: 70,
      short_drill: "Release throttle briefly before seg_02_corner_left",
      statement: "Reduce brake overlap <= 429 ms",
      status: "proposed",
      primary_metric_key: "brake_overlap_ms",
      predicates: [
        {
          metric_key: "brake_overlap_ms",
          operator: "le",
          target_low: 429,
          target_high: null,
          baseline_value: 810,
          unit: "ms",
          live_supported: true,
        },
      ],
      expected_gain_ms_low: 198,
      expected_gain_ms_high: 366,
      ref_elapsed_ms: 2800,
    },
  ],
};

const DEMO_FRAMES: OverlayFrameState[] = [
  {
    t_ms: -800,
    mode: "prestart",
    s_m: 0,
    speed_kmh: 0,
    delta_ms: null,
    delta_speed_kmh: null,
    lateral_offset_vs_line_m: null,
    current_segment_id: "seg_02_corner_left",
    active_cue: DEMO_BRIEF.cues[0],
    flash: null,
    respawn_resets: 0,
  },
  {
    t_ms: 3500,
    mode: "racing",
    s_m: 150,
    speed_kmh: 215,
    delta_ms: -120,
    delta_speed_kmh: 6.4,
    lateral_offset_vs_line_m: -0.35,
    current_segment_id: "seg_02_corner_left",
    active_cue: DEMO_BRIEF.cues[0],
    flash: null,
    respawn_resets: 0,
  },
  {
    t_ms: 7200,
    mode: "racing",
    s_m: 360,
    speed_kmh: 198,
    delta_ms: -280,
    delta_speed_kmh: 4.2,
    lateral_offset_vs_line_m: 0.12,
    current_segment_id: "seg_02_corner_left",
    active_cue: null,
    flash: {
      hypothesis_id: "hyp_ov_1",
      segment_id: "seg_02_corner_left",
      verdict: "passed",
      headline: "seg_02_corner_left: Target hit (1/1)",
      detail: "brake_overlap_ms 210.0 ms (target 429.0 ms)",
      triggered_t_ms: 7200,
      expires_t_ms: 9700,
    },
    respawn_resets: 0,
  },
];

describe("OverlayPreviewPanel integration", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("opens overlay HUD panel, pins hypothesis, and scrubs cue + flash frames", async () => {
    let prefs: OverlayPrefs = {
      lookahead_m: 120,
      flash_duration_s: 2.5,
      respawn_deviation_m: 25,
      sample_step_m: 2,
      pinned_by_map: {},
    };
    let lastPinBody: Record<string, unknown> | null = null;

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
            counts_by_status: {},
            openplanet_default_dir: "D:/OpenplanetNext/PluginStorage/vektor/runs",
            openplanet_default_exists: false,
            openplanet_default_registered: false,
            sources: [],
            recent_receipts: [],
          }),
          { status: 200 },
        );
      }
      if (url === "/api/runs") {
        return new Response(JSON.stringify({ runs: [DEMO_RUN], comparability_groups: [] }), {
          status: 200,
        });
      }
      if (url.includes("/projection")) {
        return new Response(
          JSON.stringify({
            run: DEMO_RUN,
            track: null,
            aligned: null,
            segment_outcomes: [],
            attributions: [],
            hypotheses: [
              {
                hypothesis_id: "hyp_ov_1",
                comparability_key: "ck_ov",
                segment_id: "seg_02_corner_left",
                attribution_id: "att_ov_1",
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
                recommended_drill: "Release throttle briefly",
                status: "proposed",
                baseline_run_ids: ["player_ov_1"],
                followup_run_ids: [],
                track_snapshot_id: null,
                evaluation_summary: {},
                provenance: {
                  source: "inferred",
                  adapter_id: "vektor.hypothesis",
                  adapter_version: "0.1.0",
                  confidence: 0.9,
                  evidence_refs: [],
                  note: null,
                },
              },
            ],
            report: null,
          }),
          { status: 200 },
        );
      }
      if (url.startsWith("/api/overlay/prefs")) {
        return new Response(JSON.stringify(prefs), { status: 200 });
      }
      if (url.startsWith("/api/overlay/preview/")) {
        return new Response(
          JSON.stringify({
            run_id: "player_ov_1",
            brief: DEMO_BRIEF,
            frames: DEMO_FRAMES,
          }),
          { status: 200 },
        );
      }
      if (url.startsWith("/api/overlay/pin")) {
        lastPinBody = JSON.parse(String(init?.body ?? "{}"));
        prefs = {
          ...prefs,
          pinned_by_map: {
            tm_synth_circuit_01: {
              comparability_key: "ck_ov",
              hypothesis_id: String(lastPinBody?.hypothesis_id ?? ""),
              updated_at: "2026-11-26T12:01:00Z",
            },
          },
        };
        return new Response(JSON.stringify(prefs), { status: 200 });
      }
      if (url.startsWith("/api/history/weaknesses")) {
        return new Response(
          JSON.stringify({
            player_id: "local_player",
            comparability_key: "ck_ov",
            items: [],
          }),
          { status: 200 },
        );
      }
      return new Response(JSON.stringify([]), { status: 200 });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={qc}>
        <App />
      </QueryClientProvider>,
    );

    await user.click(screen.getByRole("button", { name: /Overlay HUD/i }));
    await waitFor(() =>
      expect(screen.getByRole("heading", { name: "Recorded HUD preview" })).toBeInTheDocument(),
    );

    await user.selectOptions(screen.getByLabelText(/Pinned hypothesis for HUD/i), "hyp_ov_1");
    await user.click(screen.getByRole("button", { name: /Pin to HUD/i }));
    await waitFor(() =>
      expect(lastPinBody).toEqual({
        map_uid: "tm_synth_circuit_01",
        comparability_key: "ck_ov",
        hypothesis_id: "hyp_ov_1",
      }),
    );

    await user.click(screen.getByRole("button", { name: /Jump to Cue/i }));
    expect(screen.getByTestId("hud-active-cue")).toHaveTextContent(
      /Release throttle briefly/i,
    );
    expect(screen.getByTestId("hud-active-cue")).toHaveTextContent(/before Segment 2/i);
    expect(screen.getByTestId("hud-active-cue")).not.toHaveTextContent("seg_02_corner_left");

    await user.click(screen.getByRole("button", { name: /Jump to Flash/i }));
    expect(screen.getByTestId("hud-flash-banner")).toHaveTextContent(
      /Segment 2.*left corner: Target hit/i,
    );
  });
});
