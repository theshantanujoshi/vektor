import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { AttributionPanel } from "../components/AttributionPanel";
import type { CoachingReport, PerformanceAttribution, RunSummaryDTO } from "../types/vektor";

const sampleRun: RunSummaryDTO = {
  run_id: "player_base_4",
  player_id: "local_player",
  created_at: "2026-11-26T04:00:00Z",
  comparability_key: "ck1",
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
  event_count: 12,
  decision_count: 15,
  has_attributions: true,
  public_policy: null,
};

const sampleAttr: PerformanceAttribution = {
  attribution_id: "att_1",
  target_run_id: "player_base_4",
  reference_run_ids: ["ref_pro_1"],
  comparability_key: "ck1",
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
  sample_size_player_history: 3,
  evidence_metrics: { carryover_ms: 0, intrinsic_ms: 417 },
  explanation_summary:
    "Most supported explanation (braking_profile, confidence 0.89): accounts for an estimated 396–431 ms deficit.",
  provenance: {
    source: "inferred",
    adapter_id: "vektor.attribution",
    adapter_version: "0.1.0",
    confidence: 0.89,
    evidence_refs: ["ref_pro_1"],
    note: null,
  },
};

const sampleReport: CoachingReport = {
  report_id: "rep_1",
  player_run_id: "player_base_4",
  reference_run_ids: ["ref_pro_1"],
  comparability_key: "ck1",
  total_deficit_ms: 800,
  attributions: [sampleAttr],
  hypotheses: [],
  training_plan: [],
  summary_markdown: "Total run gap: +800 ms.",
};

describe("AttributionPanel", () => {
  it("renders hypothesis-ranking framing, bounds, onset, and triggers analyze", async () => {
    const onAnalyze = vi.fn();
    const onSelectSegment = vi.fn();
    const user = userEvent.setup();

    render(
      <AttributionPanel
        run={sampleRun}
        report={sampleReport}
        attributions={[sampleAttr]}
        selectedSegmentId={null}
        onSelectSegment={onSelectSegment}
        onAnalyze={onAnalyze}
        isAnalyzing={false}
        analyzeError={null}
      />,
    );

    expect(screen.getByText("Most supported explanation")).toBeInTheDocument();
    expect(screen.getAllByText(/396–431 ms/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("Onset")).toHaveLength(1);
    expect(screen.getByText("242.0 m")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Segment 2 · left corner" }));
    expect(onSelectSegment).toHaveBeenCalledWith("seg_02_corner_left");

    await user.click(screen.getByRole("button", { name: /Re-Analyze Run/i }));
    expect(onAnalyze).toHaveBeenCalledTimes(1);
  });
});
