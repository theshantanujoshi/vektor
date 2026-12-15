import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { NarratorCard } from "../components/NarratorCard";
import type {
  CoachingHypothesis,
  NarrationRecord,
  NarratorStatusDTO,
  RunProjectionDTO,
  RunSummaryDTO,
} from "../types/vektor";

const RUN: RunSummaryDTO = {
  run_id: "player_m3_1",
  player_id: "local_player",
  created_at: "2026-11-29T04:00:00Z",
  comparability_key: "ck_m3",
  game: "trackmania_2020",
  map_or_seed: "tm_synth_circuit_01",
  map_name: "Synthetic Proving Circuit",
  ruleset: "standard_no_tas",
  patch: "2026-01",
  is_reference: false,
  total_time_ms: 15483,
  valid_run: true,
  completed: true,
  respawn_count: 0,
  observation_count: 900,
  event_count: 10,
  decision_count: 15,
  has_attributions: true,
  public_policy: null,
};

const HYP: CoachingHypothesis = {
  hypothesis_id: "hyp_m3_1",
  comparability_key: "ck_m3",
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
  recommended_drill: "Finish braking earlier before turn-in.",
  status: "supported",
  baseline_run_ids: ["player_m3_1"],
  followup_run_ids: ["player_comp_1"],
  track_snapshot_id: "snap_1",
  evaluation_summary: {
    adhered_runs: 3,
    followup_valid_runs: 3,
    observed_effect_ms: 414.5,
    baseline_noise_95_ms: 50.68,
    minimum_practical_effect_ms: 25.0,
    required_threshold_ms: 50.68,
    noise_source: "empirical_baseline_t95",
    exit_speed_preserved: true,
    adhered_exit_speed_kmh: 215,
    baseline_exit_speed_kmh: 185,
  },
  provenance: {
    source: "inferred",
    adapter_id: "vektor.hypothesis",
    adapter_version: "0.1.0",
    confidence: 0.89,
    evidence_refs: ["att_1"],
    note: null,
  },
};

function makeProjection(): RunProjectionDTO {
  return {
    run: RUN,
    track: null,
    aligned: null,
    segment_outcomes: [],
    attributions: [
      {
        attribution_id: "att_1",
        target_run_id: RUN.run_id,
        reference_run_ids: ["ref_1"],
        comparability_key: RUN.comparability_key,
        segment_id: "seg_02_corner_left",
        rank: 1,
        support_label: "most_supported_explanation",
        deficit_ms_low: 396,
        deficit_ms_median: 417,
        deficit_ms_high: 431,
        onset_s_m: 242,
        onset_offset_before_segment_m: 12,
        primary_factor: "braking_profile",
        alternative_factors: [],
        sample_size_refs: 3,
        sample_size_player_history: 2,
        evidence_metrics: { carryover_ms: 0, intrinsic_ms: 417 },
        explanation_summary: "Most supported explanation (braking_profile).",
        provenance: HYP.provenance,
      },
    ],
    hypotheses: [HYP],
    report: {
      report_id: "rep_m3",
      player_run_id: RUN.run_id,
      reference_run_ids: ["ref_1"],
      comparability_key: RUN.comparability_key,
      total_deficit_ms: 800,
      attributions: [],
      hypotheses: [HYP],
      training_plan: [],
      summary_markdown: "Total run gap: +800 ms.",
    },
  };
}

describe("M3 NarratorPanel & Config integration in App", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("uses readable segment names in saved offline fallback explanations", () => {
    const record: NarrationRecord = {
      narration_id: "offline", scope: "run_debrief", target_id: RUN.run_id,
      comparability_key: RUN.comparability_key, input_hash: "hash",
      prompt_version: "m3.v1", validator_version: "m3.v1", model_id: "local-model",
      base_url: "http://127.0.0.1:11434/v1", status: "unavailable", is_stale: false,
      structured_output: null, rendered_markdown: "", grounding: null, latency_ms: null,
      deterministic_markdown: "**seg_02_corner_left** accounts for 439 ms. Brake before seg_02_corner_left.",
      error_code: "ENDPOINT_OFFLINE", error_message: "Local model server is offline.",
      attempt_count: 1, created_at: RUN.created_at, updated_at: RUN.created_at, completed_at: null,
    };
    const { container } = render(<NarratorCard record={record} onRegenerate={() => undefined} />);
    expect(container).toHaveTextContent("Segment 2 · left corner");
    expect(container).toHaveTextContent("439 ms");
    expect(container).not.toHaveTextContent("seg_02_corner_left");
  });

  it("configures model, polls run narration queued->ready, handles stale/unavailable, and explains hypothesis outcome", async () => {
    let statusState: NarratorStatusDTO = {
      provider: "openai_compatible",
      base_url: "http://127.0.0.1:11434/v1",
      allow_remote: false,
      endpoint_reachable: true,
      model_configured: false,
      model_id: null,
      model_available: false,
      available_models: ["qwen2.5:7b-instruct", "llama3.2:3b"],
      status_code: "model_not_configured",
      detail: "Endpoint reachable; configure a local model.",
      timeout_s: 45,
      max_context_tokens: 3072,
      max_output_tokens: 768,
      temperature: 0.2,
      queued_count: 0,
      running_count: 0,
      worker_active: true,
    };
    let runNarrations: NarrationRecord[] = [];
    let hypNarrations: NarrationRecord[] = [];
    let runPollCount = 0;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();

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
            mode: "disabled",
            state: "disabled",
            owner_pid: null,
            revision: 0,
            last_scan_at: null,
            last_error: null,
            active_pending_count: 0,
            counts_by_status: {},
            openplanet_default_dir: "D:/Openplanet/runs",
            openplanet_default_exists: false,
            openplanet_default_registered: false,
            sources: [],
            recent_receipts: [],
          }),
          { status: 200 },
        );
      }
      if (url === "/api/runs") {
        return new Response(JSON.stringify({ runs: [RUN], comparability_groups: [] }), {
          status: 200,
        });
      }
      if (url.includes("/projection")) {
        return new Response(JSON.stringify(makeProjection()), { status: 200 });
      }
      if (url.startsWith("/api/history/weaknesses")) {
        return new Response(
          JSON.stringify({ player_id: "local_player", comparability_key: "ck_m3", items: [] }),
          { status: 200 },
        );
      }
      if (url.startsWith("/api/public-sources")) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (url === "/api/narrator/status") {
        return new Response(JSON.stringify(statusState), { status: 200 });
      }
      if (url === "/api/narrator/config" && method === "PATCH") {
        const body = JSON.parse(String(init?.body ?? "{}"));
        if (String(body.base_url ?? "").includes("api.openai.com") && !body.allow_remote) {
          return new Response(
            JSON.stringify({
              error: { code: "REMOTE_ENDPOINT_REJECTED", message: "Non-loopback rejected." },
            }),
            { status: 422 },
          );
        }
        statusState = {
          ...statusState,
          model_configured: true,
          model_id: body.model ?? "qwen2.5:7b-instruct",
          model_available: true,
          status_code: "ready",
          detail: "Endpoint reachable and model ready.",
        };
        return new Response(JSON.stringify(statusState), { status: 200 });
      }
      if (url === `/api/runs/${RUN.run_id}/narrate` && method === "POST") {
        const queued: NarrationRecord = {
          narration_id: "nar_run_1",
          scope: "run_debrief",
          target_id: RUN.run_id,
          comparability_key: RUN.comparability_key,
          input_hash: "h1",
          prompt_version: "m3.v1",
          validator_version: "m3.v1",
          model_id: statusState.model_id ?? "qwen2.5:7b-instruct",
          base_url: statusState.base_url,
          status: "queued",
          is_stale: false,
          structured_output: null,
          rendered_markdown: "Total run gap: +800 ms.",
          deterministic_markdown: "Total run gap: +800 ms.",
          grounding: null,
          latency_ms: null,
          error_code: null,
          error_message: null,
          attempt_count: 0,
          created_at: "2026-11-29T04:20:00Z",
          updated_at: "2026-11-29T04:20:00Z",
          completed_at: null,
        };
        runNarrations = [queued];
        runPollCount = 0;
        return new Response(JSON.stringify(queued), { status: 202 });
      }
      if (url === `/api/runs/${RUN.run_id}/narrations`) {
        runPollCount += 1;
        if (runPollCount >= 2 && runNarrations[0]?.status === "queued") {
          runNarrations = [
            {
              ...runNarrations[0],
              status: "ready",
              latency_ms: 420.5,
              attempt_count: 1,
              grounding: {
                passed: true,
                violations: [],
                repair_attempted: false,
                fallback_used: false,
                fallback_reason: null,
              },
              structured_output: {
                headline: "Cut braking overlap in seg_02_corner_left (800 ms gap)",
                causal_summary: "Late braking overlap accounts for 417 ms.",
                priority_actions: [
                  {
                    segment_id: "seg_02_corner_left",
                    hypothesis_id: "hyp_m3_1",
                    attribution_id: "att_1",
                    action: "Finish braking earlier before turn-in.",
                    target_summary: "brake_overlap_ms le 429 ms",
                  },
                ],
                alternative_caveat: null,
                confidence_note: "Grounded against deterministic M1 evidence.",
              },
              rendered_markdown: "### Cut braking overlap in seg_02_corner_left",
            },
          ];
        }
        return new Response(JSON.stringify(runNarrations), { status: 200 });
      }
      if (url === `/api/hypotheses/${HYP.hypothesis_id}/narrate` && method === "POST") {
        const done: NarrationRecord = {
          narration_id: "nar_hyp_1",
          scope: "hypothesis_verify",
          target_id: HYP.hypothesis_id,
          comparability_key: HYP.comparability_key,
          input_hash: "hh1",
          prompt_version: "m3.v1",
          validator_version: "m3.v1",
          model_id: "qwen2.5:7b-instruct",
          base_url: statusState.base_url,
          status: "ready",
          is_stale: true,
          structured_output: {
            headline: "SUPPORTED gain verified in seg_02_corner_left",
            verdict_explanation:
              "Observed gain of 414.5 ms cleared the 50.68 ms empirical noise threshold.",
            evidence_breakdown: "3 / 3 follow-up runs adhered with exit speed preserved.",
            next_step: "Retain the braking timing cue.",
            caveat: null,
          },
          rendered_markdown: "### SUPPORTED gain verified",
          deterministic_markdown: "### Hypothesis hyp_m3_1 — SUPPORTED",
          grounding: {
            passed: true,
            violations: [],
            repair_attempted: false,
            fallback_used: false,
            fallback_reason: null,
          },
          latency_ms: 310,
          error_code: null,
          error_message: null,
          attempt_count: 1,
          created_at: "2026-11-29T04:20:05Z",
          updated_at: "2026-11-29T04:20:06Z",
          completed_at: "2026-11-29T04:20:06Z",
        };
        hypNarrations = [done];
        return new Response(JSON.stringify(done), { status: 202 });
      }
      if (url === `/api/hypotheses/${HYP.hypothesis_id}/narrations`) {
        return new Response(JSON.stringify(hypNarrations), { status: 200 });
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

    // Header Local Coach pill shows status and opens config panel.
    const pill = await screen.findByRole("button", { name: /Local Coach/i });
    expect(pill).toBeInTheDocument();
    await user.click(pill);
    expect(await screen.findByLabelText(/Narrator Endpoint URL/i)).toBeInTheDocument();

    // Select model & save config -> status transitions to ready.
    await user.selectOptions(screen.getByLabelText(/Local Model/i), "qwen2.5:7b-instruct");
    await user.click(screen.getByRole("button", { name: /Save Narrator Config/i }));
    await waitFor(() => expect(screen.getByText(/Local Coach: Ready/i)).toBeInTheDocument());

    // Explain Run polls queued -> ready and displays grounded structured card.
    await user.click(screen.getByRole("button", { name: /Explain Run/i }));
    await waitFor(
      () =>
        expect(
          screen.getByText(/Cut braking overlap in Segment 2.*left corner/i),
        ).toBeInTheDocument(),
      { timeout: 3000 },
    );
    expect(screen.getByText(/Grounded · qwen2.5:7b-instruct/i)).toBeInTheDocument();

    // Explain Hypothesis renders verification explanation + stale badge while keeping SUPPORTED badge.
    await user.click(screen.getByRole("button", { name: /Explain Outcome/i }));
    await waitFor(() =>
      expect(
        screen.getByText(/Observed gain of 414\.5 ms cleared the 50\.68 ms empirical noise/i),
      ).toBeInTheDocument(),
    );
    expect(screen.getByText(/Outdated/i)).toBeInTheDocument();
    expect(screen.getByText("SUPPORTED")).toBeInTheDocument();
  });
});
