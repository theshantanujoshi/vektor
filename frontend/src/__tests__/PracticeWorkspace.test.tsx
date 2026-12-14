import { lapLabel } from "../components/displayLabels";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import type { PracticeCohort, PracticeSessionDetail } from "../api/practice";
import { PracticeCohorts } from "../components/PracticeCohorts";
import { PracticeDeletionHistory, PracticeRuns } from "../components/PracticeRuns";
import { PracticeSessions } from "../components/PracticeSessions";
import PracticeWorkspace from "../components/PracticeWorkspace";
import type { CoachingHypothesis, ComparabilityGroupDTO, RunSummaryDTO } from "../types/vektor";

const scope = { player_id: "local_player", comparability_key: "track & rules" };
const date = "2026-12-01T10:00:00Z";
const track = {
  comparability_key: scope.comparability_key, game: "trackmania_2020", map_or_seed: "track_1",
  map_name: "Practice circuit", ruleset: "standard", patch: null,
};
const group: ComparabilityGroupDTO = { ...track, player_run_count: 3, reference_run_count: 0 };

function run(runId: string): RunSummaryDTO {
  return {
    ...track, run_id: runId, player_id: scope.player_id, created_at: date,
    is_reference: false, total_time_ms: 15000, valid_run: true, completed: true,
    respawn_count: 0, observation_count: 100, event_count: 0, decision_count: 0,
    has_attributions: false, public_policy: null,
  };
}

function session(sessionId: string, title: string, runIds: string[] = []): PracticeSessionDetail {
  return {
    ...scope, session_id: sessionId, title, status: "open", source: "manual", started_at: date,
    ended_at: null, notes: null, created_at: date, updated_at: date, run_ids: runIds,
  };
}

const hypothesis: CoachingHypothesis = {
  hypothesis_id: "hyp/one", comparability_key: scope.comparability_key, segment_id: "corner_1",
  attribution_id: "att_1", statement: "Brake before turn-in", expected_gain_ms_low: 25,
  expected_gain_ms_high: 50, target_predicates: [], recommended_drill: "Brake early", status: "proposed",
  baseline_run_ids: ["base"], followup_run_ids: [], track_snapshot_id: "snapshot_1",
  evaluation_summary: {}, provenance: {
    source: "inferred", adapter_id: "test", adapter_version: "1", confidence: 1, evidence_refs: [], note: null,
  },
};

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function http(handler: (url: URL, init: RequestInit) => Response) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (resource, init = {}) => {
    return handler(new URL(String(resource), "http://vektor.local"), init);
  });
}

function requestBody(init: RequestInit): unknown {
  return typeof init.body === "string" ? JSON.parse(init.body) : null;
}

function renderPractice(children: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{children}</QueryClientProvider>);
}

describe("Practice workstation", () => {
  afterEach(() => vi.restoreAllMocks());

  it("opens from workspace navigation without needing a spatial projection", async () => {
    http((url) => {
      switch (url.pathname) {
        case "/api/health": return json({ status: "ok" });
        case "/api/runs": return json({ runs: [run("base"), run("followup")], comparability_groups: [group] });
        case "/api/runs/base/projection":
        case "/api/runs/followup/projection": return json({}, 503);
        case "/api/watcher/status": return json({ counts_by_status: {}, revision: 0, state: "paused", mode: "disabled" });
        case "/api/narrator/status": return json({}, 503);
        case "/api/public-sources":
        case "/api/hypotheses":
        case "/api/sessions":
        case "/api/tombstones": return json([]);
        case "/api/history/weaknesses":
        case "/api/runs/base/curation":
        case "/api/runs/followup/curation": return json(null);
        case "/api/progression": return json({ ...scope, sessions: [], runs: [], best_time_ms: null });
        default: throw new Error(`Unexpected route ${url.pathname}`);
      }
    });
    const user = userEvent.setup();
    renderPractice(<App />);
    await user.click(screen.getByRole("button", { name: "Practice" }));
    expect(await screen.findByRole("heading", { name: "Sessions" })).toBeInTheDocument();
    expect(await screen.findByLabelText("Run to manage")).toHaveValue("base");
    await user.click(await screen.findByRole("button", { name: "Review lap 2, 15.000 s" }));
    await waitFor(() => expect(screen.queryByRole("heading", { name: "Sessions" })).not.toBeInTheDocument());
    await user.click(screen.getByRole("button", { name: "Practice" }));
    await waitFor(() => expect(screen.getByLabelText("Run to manage")).toHaveValue("followup"));
  });

  it("starts, renames, assigns, splits, closes and backfills sessions", async () => {
    const user = userEvent.setup();
    let current = session("session 1", "First session", ["base", "followup"]);
    let divided: PracticeSessionDetail | null = null;
    let next: PracticeSessionDetail | null = null;
    let startedPayload: unknown;
    let splitPayload: unknown;
    let backfillPayload: unknown;
    http((url, init) => {
      switch (`${init.method ?? "GET"} ${url.pathname}`) {
        case "GET /api/sessions":
          expect(Object.fromEntries(url.searchParams)).toEqual(scope);
          return json([current, divided, next].filter(Boolean));
        case "GET /api/sessions/session%201": return json(current);
        case "GET /api/sessions/split": return json(divided);
        case "GET /api/sessions/new": return json(next);
        case "PATCH /api/sessions/session%201":
          expect(requestBody(init)).toEqual({ title: "Corner practice" });
          current = { ...current, title: "Corner practice" };
          return json(current);
        case "POST /api/sessions/session%201/assign":
          expect(requestBody(init)).toEqual({ run_id: "unassigned" });
          current = { ...current, run_ids: [...current.run_ids, "unassigned"] };
          return json({ run_id: "unassigned", session_id: "session 1" });
        case "POST /api/sessions/session%201/split":
          splitPayload = requestBody(init);
          divided = { ...session("split", "Follow-ups", ["followup"]), status: "closed" };
          current = { ...current, run_ids: ["base", "unassigned"] };
          return json(divided, 201);
        case "POST /api/sessions/session%201/close":
          current = { ...current, status: "closed" };
          return json(current);
        case "POST /api/sessions":
          startedPayload = requestBody(init);
          next = session("new", "Next session");
          return json(next, 201);
        case "POST /api/sessions/backfill":
          backfillPayload = requestBody(init);
          return json(null);
        default: throw new Error(`Unexpected route ${init.method} ${url.pathname}`);
      }
    });
    renderPractice(<PracticeSessions scope={scope} runs={[run("base"), run("followup"), run("unassigned")]} />);

    const title = await screen.findByRole("textbox", { name: "Session title" });
    await user.clear(title);
    await user.type(title, "Corner practice");
    await user.click(screen.getByRole("button", { name: "Rename" }));
    await screen.findByText("Renamed session to Corner practice.");

    await user.selectOptions(screen.getByLabelText("Run to assign"), "unassigned");
    await user.click(screen.getByRole("button", { name: "Assign run" }));
    await screen.findByText("Lap assigned to this session.");
    expect(within(screen.getByRole("list", { name: "Assigned runs" })).getByText(lapLabel(run("unassigned"), [run("base"), run("followup"), run("unassigned")]))).toBeInTheDocument();

    await user.click(screen.getByText("Split session", { selector: "summary" }));
    await user.click(screen.getByRole("checkbox", { name: lapLabel(run("followup"), [run("base"), run("followup"), run("unassigned")]) }));
    await user.type(screen.getByLabelText("Split session title"), "Follow-ups");
    await user.click(screen.getByRole("button", { name: "Move selected runs" }));
    await screen.findByText("Moved 1 run to Follow-ups.");
    expect(splitPayload).toEqual({ title: "Follow-ups", run_ids: ["followup"] });

    await user.selectOptions(screen.getByLabelText("Session", { exact: true }), "session 1");
    await user.click(screen.getByRole("checkbox", { name: "Close the open session when starting a new one" }));
    await user.click(await screen.findByRole("button", { name: "Close session" }));
    await screen.findByText("Session closed.");
    await user.type(screen.getByLabelText("New session title"), "Next session");
    await user.click(screen.getByRole("button", { name: "Start session" }));
    await screen.findByText("Started Next session.");
    expect(startedPayload).toEqual({ ...scope, title: "Next session", close_existing: false });

    await user.click(screen.getByRole("button", { name: "Backfill unassigned runs" }));
    await screen.findByText("No unassigned runs were found.");
    expect(backfillPayload).toEqual(scope);
  });

  it("loads progression and surfaces unavailable storage without taking down the workstation", async () => {
    let ready = false;
    http((url) => {
      if (url.pathname === "/api/hypotheses" || url.pathname === "/api/tombstones") return json([]);
      if (url.pathname === "/api/runs/base/curation") return json(null);
      if (url.pathname === "/api/sessions") return json([]);
      if (url.pathname === "/api/progression") {
        expect(Object.fromEntries(url.searchParams)).toEqual(scope);
        if (!ready) return json({ error: { code: "PRACTICE_STORE_UNREADY", message: "Hidden technical details" } }, 503);
        return json({
          ...scope, sessions: [], best_time_ms: 14500,
          runs: [{ run_id: "base", session_id: null, created_at: date, total_time_ms: 14500, best_so_far_ms: 14500 }],
        });
      }
      throw new Error(`Unexpected route ${url.pathname}`);
    });
    const user = userEvent.setup();
    renderPractice(<PracticeWorkspace runs={[run("base")]} groups={[group]} activeRun={run("base")} />);
    const progression = screen.getByRole("region", { name: "Practice progression" });
    expect(await within(progression).findByRole("alert")).toHaveTextContent("Practice storage is temporarily unavailable");
    expect(screen.getByRole("heading", { name: "Sessions" })).toBeInTheDocument();
    ready = true;
    await user.click(within(progression).getByRole("button", { name: "Try again" }));
    expect(await within(progression).findByRole("table")).toHaveTextContent("14.500 s");
  });

  it("shows both saved finishes in the active session when neither is eligible for a best", async () => {
    const first = { ...run("lap-a"), total_time_ms: 20364, valid_run: false, inferred_wall_impact_count: 23 };
    const second = { ...run("lap-b"), total_time_ms: 20315, valid_run: false, inferred_wall_impact_count: 18, created_at: "2026-12-01T10:02:00Z" };
    const active = session("live", "Evening laps", [first.run_id, second.run_id]);
    const onReview = vi.fn();
    http((url) => {
      if (url.pathname === "/api/sessions") return json([active]);
      if (url.pathname === "/api/sessions/live") return json(active);
      if (url.pathname === "/api/progression") return json({ ...scope, best_time_ms: null, sessions: [active], runs: [] });
      if (url.pathname.endsWith("/curation")) return json(null);
      if (url.pathname === "/api/hypotheses" || url.pathname === "/api/tombstones") return json([]);
      throw new Error(`Unexpected route ${url.pathname}`);
    });
    const user = userEvent.setup();
    renderPractice(<PracticeWorkspace groups={[group]} activeRun={second} runs={[second, run("unassigned"), first]} onReviewRun={onReview} />);
    const sheet = within(screen.getByRole("region", { name: "Recorded laps" }));
    await sheet.findByRole("heading", { name: "Evening laps" });
    expect(await sheet.findByText("2 saved captures")).toBeInTheDocument();
    expect(sheet.getAllByRole("listitem").map((row) => row.textContent)).toEqual([
      expect.stringContaining("20.364 s"), expect.stringContaining("20.315 s"),
    ]);
    expect(sheet.getByText("Invalid · 18 inferred wall impacts")).toBeInTheDocument();
    expect(await screen.findByText("0 eligible laps")).toBeInTheDocument();
    await user.click(sheet.getByRole("button", { name: "Review lap 2, 20.315 s" }));
    expect(onReview).toHaveBeenCalledWith("lap-b");
    await user.selectOptions(sheet.getByLabelText("Session to review"), "");
    expect(await sheet.findByText("3 saved captures")).toBeInTheDocument();
  });

  it("acknowledges a recovered verdict and limits staging to available runs from the selected player", async () => {
    let sync = "ambiguous_verdict";
    const cohortPath = "/api/hypotheses/hyp%2Fone/cohort";
    http((url, init) => {
      if (url.pathname === "/api/hypotheses") return json([hypothesis]);
      if (url.pathname === "/api/sessions" || url.pathname.endsWith("/staged-runs")) return json([]);
      if (url.pathname === cohortPath + "/acknowledge") {
        expect(requestBody(init)).toEqual({ decision_note: "Checked the result" });
        sync = "in_sync";
      }
      if (url.pathname.startsWith(cohortPath)) return json({ hypothesis_status: "inconclusive", status_sync: sync, session_ids: [] });
      throw new Error(`Unexpected route ${url.pathname}`);
    });
    const user = userEvent.setup();
    renderPractice(<PracticeCohorts scope={scope} runs={[run("base"), run("clean"),
      { ...run("elsewhere"), player_id: "another" }, { ...run("ignored"), curation_status: "excluded" },
      { ...run("in-flight"), curation_status: "deleting" }]} />);
    const option = await screen.findByRole("checkbox", { name: lapLabel(run("clean"), [run("base"), run("clean"), run("elsewhere"), run("ignored"), run("in-flight")]) });
    expect(option).toBeDisabled();
    expect(screen.getAllByRole("checkbox")).toHaveLength(1);
    await user.type(screen.getByLabelText("Decision note (optional)"), "Checked the result");
    await user.click(screen.getByRole("button", { name: "Acknowledge recovered verdict" }));
    await screen.findByText("Recovered verdict acknowledged.");
    expect(option).toBeEnabled();
  });

  it("resolves an interrupted deletion and can requeue a restored capture", async () => {
    let status = "pending";
    http((url, init) => {
      if (url.pathname === "/api/tombstones") return json([{ tombstone_id: "t1", run_id: "lap-a", status,
        pending_stage: status === "pending" ? "reconcile_failed" : null, deleted_at: date, reason: "Duplicate" }]);
      if (url.pathname.endsWith("/resolve-delete")) {
        expect(requestBody(init)).toEqual({ action: "finalize", reason: "Confirmed missing" });
        status = "active";
        return json({ delete_outcome: { deleted: true }, cancel_report: null });
      }
      if (url.pathname.endsWith("/restore")) {
        expect(requestBody(init)).toMatchObject({ requeue_watcher: true });
        status = "restored";
        return json({ future_ingestion_unblocked: true, requeue_status: "source_missing" });
      }
      throw new Error(`Unexpected route ${url.pathname}`);
    });
    const user = userEvent.setup();
    renderPractice(<PracticeDeletionHistory />);
    await user.click(await screen.findByText("Resolve interrupted deletion"));
    await user.selectOptions(screen.getByLabelText("Recovery action"), "finalize");
    expect(screen.getByRole("button", { name: "Confirm finalization" })).toBeDisabled();
    await user.type(screen.getByLabelText("Resolution reason"), "Confirmed missing");
    await user.click(screen.getByRole("button", { name: "Confirm finalization" }));
    await user.click(await screen.findByRole("button", { name: "Allow reimport for lap-a" }));
    await user.click(screen.getByLabelText("Requeue the original watched capture"));
    await user.click(screen.getByRole("button", { name: "Confirm reimport access" }));
    expect(await screen.findByText(/original watched capture is missing/)).toBeInTheDocument();
  });

  it("curates and marks runs, requires a deletion confirmation and cancels a queued delete", async () => {
    let curation = "active";
    let pending = true;
    const fetch = http((url, init) => {
      switch (`${init.method ?? "GET"} ${url.pathname}`) {
        case "GET /api/runs/run%2F1/curation": return json({ run_id: "run/1", curation_status: curation });
        case "POST /api/runs/run%2F1/exclude": curation = "excluded"; return json({ curation_status: curation });
        case "POST /api/runs/run%2F1/restore": curation = "active"; return json({ curation_status: curation });
        case "POST /api/runs/run%2F1/reference":
          expect(requestBody(init)).toEqual({ is_reference: true });
          return json({ run_id: "run/1", is_reference: true });
        case "DELETE /api/runs/run%2F1":
          expect(Object.fromEntries(url.searchParams)).toEqual({ force: "false", delete_source_file: "true", reason: "Duplicate" });
          return json({ deleted: true, already_deleted: false, all_requested_files_removed: true });
        case "GET /api/tombstones":
          return json([{ tombstone_id: "tomb_1", run_id: "pending-run", status: pending ? "pending" : "cancelled", ...scope }]);
        case "POST /api/runs/pending-run/cancel-delete":
          pending = false;
          return json({ cancelled: true, complete_rollback: false });
        default: throw new Error(`Unexpected route ${init.method} ${url.pathname}`);
      }
    });
    const user = userEvent.setup();
    renderPractice(<><PracticeRuns runs={[run("run/1")]} /><PracticeDeletionHistory /></>);
    const management = within(screen.getByRole("region", { name: "Run management" }));
    await management.findByText("Active in repository");
    await user.click(management.getByRole("button", { name: "Exclude from practice" }));
    await management.findByText("Run excluded from practice.");
    await user.click(management.getByRole("button", { name: "Restore to practice" }));
    await management.findByText("Run restored to practice.");
    await user.click(management.getByRole("button", { name: "Mark as reference" }));
    await management.findByText("Run marked as a reference.");

    const remove = management.getByRole("button", { name: "Delete run" });
    await user.click(remove);
    expect(management.getByRole("button", { name: "Keep run" })).toHaveFocus();
    await user.keyboard("{Escape}");
    expect(remove).toHaveFocus();
    expect(fetch.mock.calls.some(([, init]) => init?.method === "DELETE")).toBe(false);
    await user.click(remove);
    await user.type(management.getByLabelText("Deletion reason (optional)"), "Duplicate");
    await user.click(management.getByRole("checkbox", { name: "Also delete the original watched capture" }));
    await user.click(management.getByRole("button", { name: "Confirm delete" }));
    await management.findByText("Run deleted.");

    await user.click(screen.getByRole("button", { name: "Cancel deletion for pending-run" }));
    expect(await screen.findByText("Deletion cancelled. Watcher changes need attention.")).toBeInTheDocument();
  });

  it("starts, focuses, stages, verifies, continues and confirms resetting a cohort", async () => {
    let cohort: PracticeCohort | null = null;
    let stage: string[] = [];
    const cohortRoot = "/api/hypotheses/hyp%2Fone";
    const fetch = http((url, init) => {
      switch (`${init.method ?? "GET"} ${url.pathname}`) {
        case "GET /api/sessions": return json([session("session-a", "Practice A")]);
        case "GET /api/hypotheses": return json([hypothesis]);
        case `GET ${cohortRoot}/cohort`: return json(cohort);
        case `GET ${cohortRoot}/staged-runs`: return json(stage);
        case `POST ${cohortRoot}/cohort`:
          expect(requestBody(init)).toEqual({ session_id: "session-a" });
          cohort = {
            hypothesis_id: hypothesis.hypothesis_id, comparability_key: scope.comparability_key,
            hypothesis_status: "testing", status_sync: "in_sync", focus_session_id: null,
            focused_map_uid: null, session_ids: ["session-a"],
          };
          return json(cohort);
        case `POST ${cohortRoot}/focus`:
          expect(requestBody(init)).toEqual({ session_id: "session-a" });
          if (cohort) cohort = { ...cohort, focus_session_id: "session-a" };
          return json(cohort);
        case `POST ${cohortRoot}/staged-runs`:
          expect(requestBody(init)).toEqual({ run_id: "followup", state: "included" });
          stage = ["followup"];
          return json(cohort);
        case `POST ${cohortRoot}/verify-staged`:
          if (cohort) cohort = { ...cohort, hypothesis_status: "inconclusive" };
          return json({ updated_hypothesis: { ...hypothesis, status: "inconclusive" }, staged_run_ids: stage });
        case `POST ${cohortRoot}/continue`:
          if (cohort) cohort = { ...cohort, hypothesis_status: "testing" };
          return json(cohort);
        case `POST ${cohortRoot}/reset`:
          if (cohort) cohort = { ...cohort, hypothesis_status: "proposed", focus_session_id: null, session_ids: [] };
          stage = [];
          return json(cohort);
        default: throw new Error(`Unexpected route ${init.method} ${url.pathname}`);
      }
    });
    const user = userEvent.setup();
    renderPractice(<PracticeCohorts scope={scope} runs={[run("base"), run("followup")]} />);
    await screen.findByText("No practice cohort has been started for this hypothesis.");
    await user.selectOptions(screen.getByLabelText("Cohort session"), "session-a");
    await user.click(screen.getByRole("button", { name: "Start testing" }));
    await screen.findByText("Hypothesis is ready for testing.");
    await user.click(screen.getByRole("button", { name: "Focus session" }));
    await screen.findByText("Focused on Practice A.");
    expect(screen.queryByRole("checkbox", { name: lapLabel(run("base"), [run("base"), run("followup")]) })).not.toBeInTheDocument();
    await user.click(screen.getByRole("checkbox", { name: lapLabel(run("followup"), [run("base"), run("followup")]) }));
    await screen.findByText(`Staged ${lapLabel(run("followup"), [run("base"), run("followup")])}.`);
    expect(screen.getByRole("checkbox", { name: lapLabel(run("followup"), [run("base"), run("followup")]) })).toBeChecked();
    await user.click(screen.getByRole("button", { name: "Verify staged runs" }));
    await screen.findByText("Verification complete. Inconclusive.");
    await user.click(screen.getByRole("button", { name: "Continue testing" }));
    await screen.findByText("Hypothesis is ready for testing.");

    await user.click(screen.getByRole("button", { name: "Reset cohort" }));
    expect(fetch.mock.calls.some(([url]) => String(url).endsWith("/reset"))).toBe(false);
    await user.click(screen.getByRole("button", { name: "Confirm reset" }));
    await screen.findByText("Cohort reset to Proposed.");
    await waitFor(() => expect(screen.getByRole("checkbox", { name: lapLabel(run("followup"), [run("base"), run("followup")]) })).not.toBeChecked());
  });
});
