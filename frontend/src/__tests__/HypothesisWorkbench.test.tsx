import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { HypothesisWorkbench } from "../components/HypothesisWorkbench";
import type { CoachingHypothesis, RunSummaryDTO } from "../types/vektor";

const sampleHyp: CoachingHypothesis = {
  hypothesis_id: "hyp_1",
  comparability_key: "ck1",
  segment_id: "seg_02_corner_left",
  attribution_id: "att_1",
  statement: "Reducing brake-while-steering overlap recovers 198–366 ms.",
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
  recommended_drill: "Finish primary braking earlier before turn-in.",
  status: "proposed",
  baseline_run_ids: ["player_base_1"],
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

const followupRun: RunSummaryDTO = {
  run_id: "player_complied_1",
  player_id: "local_player",
  created_at: "2026-11-26T04:01:00Z",
  comparability_key: "ck1",
  game: "trackmania_2020",
  map_or_seed: "tm_synth_circuit_01",
  map_name: "Synthetic Proving Circuit",
  ruleset: "standard_no_tas",
  patch: "2026-01",
  is_reference: false,
  total_time_ms: 14710,
  valid_run: true,
  completed: true,
  respawn_count: 0,
  observation_count: 880,
  event_count: 10,
  decision_count: 15,
  has_attributions: false,
  public_policy: null,
};

describe("HypothesisWorkbench", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("keeps an empty segment selected and can return to the whole lap", async () => {
    const qc = new QueryClient();
    const onClearSegment = vi.fn();
    render(
      <QueryClientProvider client={qc}>
        <HypothesisWorkbench hypotheses={[sampleHyp]} comparablePlayerRuns={[followupRun]}
          selectedSegmentId="seg_01_straight" onClearSegment={onClearSegment} />
      </QueryClientProvider>,
    );
    expect(screen.queryByText(sampleHyp.statement)).toBeNull();
    expect(screen.getByText("No coaching hypotheses for this segment.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Show whole lap" }));
    expect(onClearSegment).toHaveBeenCalledOnce();
  });

  it("verifies selected follow-up runs and renders empirical verdict metrics", async () => {
    const updatedHyp: CoachingHypothesis = {
      ...sampleHyp,
      status: "supported",
      followup_run_ids: ["player_complied_1"],
      evaluation_summary: {
        adhered_runs: 3,
        followup_valid_runs: 3,
        observed_effect_ms: 414.5,
        baseline_noise_95_ms: 50.68,
        minimum_practical_effect_ms: 25.0,
        required_threshold_ms: 50.68,
        noise_source: "empirical_baseline_t95",
        exit_speed_preserved: 1.0,
        adhered_exit_speed_kmh: 215.0,
        baseline_exit_speed_kmh: 185.0,
      },
    };

    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify(updatedHyp), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const user = userEvent.setup();
    const { rerender } = render(
      <QueryClientProvider client={qc}>
        <HypothesisWorkbench
          hypotheses={[sampleHyp]}
          comparablePlayerRuns={[followupRun]}
          selectedSegmentId={null}
        />
      </QueryClientProvider>,
    );

    await user.click(screen.getByRole("checkbox"));
    await user.click(screen.getByRole("button", { name: /Verify Hypothesis/i }));

    await waitFor(() => {
      expect(globalThis.fetch).toHaveBeenCalledTimes(1);
    });

    // Re-render with invalidated updated hypothesis returned from backend.
    rerender(
      <QueryClientProvider client={qc}>
        <HypothesisWorkbench
          hypotheses={[updatedHyp]}
          comparablePlayerRuns={[followupRun]}
          selectedSegmentId={null}
        />
      </QueryClientProvider>,
    );

    expect(screen.getByText("SUPPORTED")).toBeInTheDocument();
    expect(screen.getByText("414.5 ms")).toBeInTheDocument();
    expect(screen.getByText(/empirical_baseline_t95/)).toBeInTheDocument();
    expect(screen.getByText(/YES/)).toBeInTheDocument();
  });
});
