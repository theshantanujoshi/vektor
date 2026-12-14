import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AssistantPanel } from "../components/assistant/AssistantPanel";
import { AssistantChart } from "../components/assistant/AssistantCharts";
import type { AssistantMessageDTO, AssistantWorkspaceContext, ChartSpecDTO, IntelligenceStatusDTO } from "../types/intelligence";

const context: AssistantWorkspaceContext = { active_section: "overview", selected_comp_key: "comp 1", selected_run_id: "run_1", selected_segment_id: null, hovered_s_m: null, practice_session_id: null };
const status: IntelligenceStatusDTO = { ollama_status: "endpoint_offline", ollama_model: null, capture_active: true, worker_busy: false, indexing_revision: 1, indexed_runs: 6, trainable_runs: 4, active_insights_count: 0, trained_models_count: 0, readiness_progress: { anomaly_runs_collected: 4, anomaly_runs_required: 15, supervised_runs_collected: 4, supervised_runs_required: 50 }, detail: "Local endpoint unavailable." };
const chart: ChartSpecDTO = { chart_id: "c1", title: "Lap trend", kind: "band", x_label: "Lap", y_label: "Time (ms)", series: [{ name: "You", color: "url(javascript:alert(1))", points: [{ x: 1, y: 120, low: 100, high: 140 }, { x: 2, y: 110, low: 90, high: 130 }] }] };
const message: AssistantMessageDTO = { message_id: "m1", role: "assistant", content: "**Median: 110 ms**\n\n<script>alert(1)</script>", created_at: "2026-12-11T00:00:00Z", charts: [chart], citations: [{ kind: "run", id: "run_1", label: "Captured lap", detail: "Measured timing" }], actions: [{ label: "Open lap", action: "open_lap", run_id: "run_1" }, { label: "Focus corner", action: "focus_segment", segment_id: "seg_02_corner_left" }, { label: "Unsafe section", action: "open_section", section: "javascript:alert(1)" }], confidence_note: "Association only; small sample.", evidence_type: "deterministic" };
const conversation = { conversation_id: "conversation/1", title: "Baseline comparison", player_id: "local_player", comparability_key: "comp 1", created_at: "2026-12-11", updated_at: "2026-12-11", message_count: 1 };
const json = (value: unknown) => new Response(JSON.stringify(value), { status: 200, headers: { "Content-Type": "application/json" } });

function mockApi(overrides: { ready?: boolean; chat?: () => Promise<Response> } = {}) {
  let deleted = false;
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input), method = init?.method ?? "GET";
    if (url === "/api/intelligence/status") return json(overrides.ready ? { ...status, ollama_status: "ready", capture_active: false } : status);
    if (url.startsWith("/api/intelligence/insights?")) return json({ insights: [], anomalies: [], baselines: [], models: [] });
    if (url === "/api/intelligence/conversations") return json({ conversations: deleted ? [] : [conversation] });
    if (url === "/api/intelligence/conversations/conversation%2F1" && method === "DELETE") { deleted = true; return json({ deleted: true, conversation_id: conversation.conversation_id }); }
    if (url === "/api/intelligence/conversations/conversation%2F1") return json({ conversation, messages: [message] });
    if (url === "/api/intelligence/chat") return overrides.chat ? overrides.chat() : json({ conversation_id: conversation.conversation_id, message, degraded: true, ollama_used: false });
    if (url === "/api/intelligence/reset-models") return json({ cleared_models: 2, cleared_insights: 3 });
    if (url === "/api/intelligence/retrain") return json({ scheduled: true, capture_blocked: false, models_trained: 0, insights_generated: 0, detail: "Training scheduled." });
    throw new Error(`Unexpected request ${method} ${url}`);
  });
}

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("Embedded Analyst", () => {
  it("submits context, preserves deterministic metrics offline, and dispatches safe deep-link actions", async () => {
    const fetch = mockApi(), user = userEvent.setup(), openLap = vi.fn(), focus = vi.fn(), navigate = vi.fn();
    const { container } = render(<AssistantPanel context={context} onOpenLap={openLap} onFocusSegment={focus} onNavigateSection={navigate} />);
    expect(await screen.findByText(/4 \/ 15 clean runs collected for segment anomaly baseline/)).toBeInTheDocument();
    expect(screen.getByText(/4 \/ 50 clean runs collected for supervised models/)).toBeInTheDocument();
    expect(screen.getByText(/Capture-First active: training paused/)).toBeInTheDocument();
    expect(screen.getByText(/Degraded mode/)).toBeInTheDocument();
    await user.type(screen.getByLabelText("Ask the Analyst"), "Compare my laps{Enter}");
    expect(await screen.findByText("Median: 110 ms")).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith("/api/intelligence/chat", expect.objectContaining({ method: "POST", body: JSON.stringify({ conversation_id: null, message: "Compare my laps", context }) }));
    expect(screen.getByRole("img", { name: /Lap trend: Time \(ms\) by Lap/ })).toBeInTheDocument();
    expect(screen.getByText("run: Captured lap")).toBeInTheDocument();
    expect(screen.getByText("Association only; small sample.")).toBeInTheDocument();
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("polygon")).not.toBeNull();
    expect(container.innerHTML).not.toContain('fill="url(');
    await user.click(screen.getByRole("button", { name: "Open lap" }));
    await user.click(screen.getByRole("button", { name: "Focus corner" }));
    expect(openLap).toHaveBeenCalledWith("run_1"); expect(focus).toHaveBeenCalledWith("seg_02_corner_left");
    expect(screen.getByRole("button", { name: "Unsafe section" })).toBeDisabled(); expect(navigate).not.toHaveBeenCalled();
  });

  it("loads and deletes a persisted conversation using an encoded identifier", async () => {
    const fetch = mockApi(), user = userEvent.setup();
    render(<AssistantPanel context={context} />);
    await screen.findByRole("option", { name: "Baseline comparison · You" });
    await user.selectOptions(screen.getByLabelText("Conversation history"), conversation.conversation_id);
    expect(await screen.findByText("Median: 110 ms")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Delete conversation" }));
    expect(await screen.findByText("Conversation deleted.")).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith("/api/intelligence/conversations/conversation%2F1", { method: "DELETE" });
    expect(screen.queryByText("Median: 110 ms")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Conversation history")).toHaveValue("");
  });

  it("requires reset confirmation, supports Escape cancellation, and restores focus", async () => {
    const fetch = mockApi(), user = userEvent.setup();
    render(<AssistantPanel context={context} />);
    await user.click(screen.getByRole("tab", { name: "Insights" }));
    const reset = screen.getByRole("button", { name: "Reset learned state" });
    await user.click(reset);
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel reset" })).toHaveFocus();
    expect(fetch.mock.calls.some(([url]) => url === "/api/intelligence/reset-models")).toBe(false);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(); expect(reset).toHaveFocus();
    await user.click(reset); await user.click(screen.getByRole("button", { name: "Confirm reset" }));
    expect(await screen.findByText("Cleared 2 models and 3 insights.")).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith("/api/intelligence/reset-models", { method: "POST" });
  });

  it("uses keyboard tabs and Escape collapse, and retrains only outside capture", async () => {
    mockApi({ ready: true }); const user = userEvent.setup(); render(<AssistantPanel context={context} />);
    await screen.findByText("Ollama: Ready");
    const chat = screen.getByRole("tab", { name: "Chat" }); chat.focus(); await user.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: "Insights" })).toHaveFocus();
    await user.click(screen.getByRole("button", { name: "Retrain" }));
    expect(await screen.findByText("Training scheduled.")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(screen.getByRole("button", { name: "Expand Analyst" })).toHaveFocus();
    expect(screen.queryByRole("tab", { name: "Insights" })).not.toBeInTheDocument();
  });

  it("prevents duplicate in-flight submissions and leaves a failed prompt available to retry", async () => {
    let resolve!: (value: Response) => void;
    const fetch = mockApi({ chat: () => new Promise((done) => { resolve = done; }) });
    const user = userEvent.setup(); render(<AssistantPanel context={context} />);
    const composer = screen.getByLabelText("Ask the Analyst");
    await user.type(composer, "Compare{Enter}");
    expect(composer).toBeDisabled();
    expect(fetch.mock.calls.filter(([url]) => url === "/api/intelligence/chat")).toHaveLength(1);
    resolve(new Response(JSON.stringify({ error: { code: "BUSY", message: "Please retry" } }), { status: 503 }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Please retry (BUSY)");
    expect(composer).toHaveValue("Compare"); expect(composer).toBeEnabled();
  });

  it("keeps capture-blocked training disabled and exposes refreshable empty learned states", async () => {
    mockApi(); const user = userEvent.setup(); render(<AssistantPanel context={context} />);
    await screen.findByText(/4 \/ 15 clean runs/); await user.click(screen.getByRole("tab", { name: "Insights" }));
    expect(screen.getByRole("button", { name: "Retrain" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Refresh" }));
    expect(await screen.findByText(/No trained models yet/)).toBeInTheDocument();
    expect(screen.getByText(/No learned insights yet/)).toBeInTheDocument();
  });
});

describe("Assistant charts", () => {
  it.each(["line", "scatter", "bar", "band"] as const)("renders accessible %s charts and a data table", (kind) => {
    const { container } = render(<AssistantChart chart={{ ...chart, kind }} />);
    expect(screen.getByRole("img")).toHaveAccessibleName("Lap trend: Time (ms) by Lap");
    expect(within(screen.getByRole("table")).getByText("Time (ms)")).toBeInTheDocument();
    expect(container.innerHTML).not.toMatch(/(?:cx|cy|width|height)="(?:NaN|Infinity)/);
  });
  it("guards empty and non-finite series", () => {
    render(<AssistantChart chart={{ ...chart, series: [{ name: "Invalid", points: [{ x: 1, y: NaN }] }] }} />);
    expect(screen.getByText("No chart data available.")).toBeInTheDocument();
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
  });
});
