import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import type { WatcherStatusDTO } from "../types/vektor";

function makeStatus(overrides?: Partial<WatcherStatusDTO>): WatcherStatusDTO {
  return {
    mode: "embedded",
    state: "running",
    owner_pid: 4242,
    revision: 1,
    last_scan_at: "2026-11-26T10:00:00Z",
    last_error: null,
    active_pending_count: 0,
    counts_by_status: {
      pending_settle: 0,
      ingested: 1,
      duplicate: 0,
      failed: 1,
      ignored: 0,
    },
    openplanet_default_dir: "D:/OpenplanetNext/PluginStorage/vektor/runs",
    openplanet_default_exists: true,
    openplanet_default_registered: false,
    sources: [
      {
        source_id: "src_1",
        root_path: "D:/telemetry/inbox",
        label: "Inbox",
        role: "auto",
        recursive: true,
        enabled: true,
        auto_analyze: false,
        scan_existing: true,
        is_default_openplanet: false,
        exists_on_disk: true,
        created_at: "2026-11-26T10:00:00Z",
        updated_at: "2026-11-26T10:00:00Z",
      },
    ],
    recent_receipts: [
      {
        source_path: "D:/telemetry/inbox/broken.jsonl",
        filename: "broken.jsonl",
        source_id: "src_1",
        status: "failed",
        run_id: null,
        duplicate_of_path: null,
        is_reference: false,
        analysis_status: "not_requested",
        attempt_count: 1,
        last_error: "Malformed JSONL on line 1",
        source_missing: false,
        first_seen_at: "2026-11-26T10:00:00Z",
        updated_at: "2026-11-26T10:00:00Z",
      },
      {
        source_path: "D:/telemetry/inbox/good.jsonl",
        filename: "good.jsonl",
        source_id: "src_1",
        status: "ingested",
        run_id: "op_good_1",
        duplicate_of_path: null,
        is_reference: false,
        analysis_status: "not_requested",
        attempt_count: 1,
        last_error: null,
        source_missing: false,
        first_seen_at: "2026-11-26T10:00:00Z",
        updated_at: "2026-11-26T10:00:00Z",
      },
    ],
    ...overrides,
  };
}

describe("WatcherManagerPanel integration in App", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("displays status pill, toggles manager, adds folder, retries failed receipt, and pauses", async () => {
    let curStatus = makeStatus();
    let runsRequests = 0;

    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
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
      if (url.startsWith("/api/runs")) {
        runsRequests += 1;
        return new Response(JSON.stringify({ runs: [], comparability_groups: [] }), { status: 200 });
      }
      if (url === "/api/watcher/status") {
        return new Response(JSON.stringify(curStatus), { status: 200 });
      }
      if (url === "/api/watcher/sources" && method === "POST") {
        const body = JSON.parse(String(init?.body ?? "{}"));
        curStatus = makeStatus({
          revision: curStatus.revision + 1,
          sources: [
            ...curStatus.sources,
            {
              source_id: "src_2",
              root_path: body.root_path,
              label: body.label ?? "New Folder",
              role: body.role ?? "auto",
              recursive: true,
              enabled: true,
              auto_analyze: Boolean(body.auto_analyze),
              scan_existing: true,
              is_default_openplanet: false,
              exists_on_disk: true,
              created_at: "2026-11-26T10:01:00Z",
              updated_at: "2026-11-26T10:01:00Z",
            },
          ],
        });
        return new Response(JSON.stringify(curStatus.sources[1]), { status: 201 });
      }
      if (url === "/api/watcher/receipts/retry" && method === "POST") {
        curStatus = makeStatus({
          revision: curStatus.revision + 1,
          counts_by_status: {
            pending_settle: 1,
            ingested: 1,
            duplicate: 0,
            failed: 0,
            ignored: 0,
          },
          recent_receipts: [
            { ...curStatus.recent_receipts[0], status: "pending_settle", last_error: null },
            curStatus.recent_receipts[1],
          ],
        });
        return new Response(
          JSON.stringify({
            requeued_paths: ["D:/telemetry/inbox/broken.jsonl"],
            watcher_mode: "embedded",
          }),
          { status: 200 },
        );
      }
      if (url === "/api/watcher/pause" && method === "POST") {
        curStatus = makeStatus({ ...curStatus, state: "paused", revision: curStatus.revision + 1 });
        return new Response(JSON.stringify(curStatus), { status: 200 });
      }
      if (url.startsWith("/api/public-sources")) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      return new Response(JSON.stringify([]), { status: 200 });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <App />
      </QueryClientProvider>,
    );

    const pill = await screen.findByRole("button", { name: /Watcher: Active \(1\)/i });
    expect(screen.getByText(/1 failed/i)).toBeInTheDocument();

    const user = userEvent.setup();
    await user.click(pill);

    expect(await screen.findByText(/Watch Sources & Live Ingestion/i)).toBeInTheDocument();
    expect(screen.getByText(/Detected local Openplanet folder/i)).toBeInTheDocument();
    expect(screen.getByText("broken.jsonl")).toBeInTheDocument();

    await user.type(screen.getByLabelText(/Watch directory path/i), "D:/telemetry/extra");
    await user.click(screen.getByRole("button", { name: /Add Folder/i }));

    await waitFor(() => {
      expect(screen.getByText("D:/telemetry/extra")).toBeInTheDocument();
    });

    const retryButtons = screen.getAllByRole("button", { name: /^Retry$/i });
    await user.click(retryButtons[0]);

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/watcher/receipts/retry",
        expect.objectContaining({ method: "POST" }),
      );
    });

    await user.click(screen.getByRole("button", { name: /^Pause$/i }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Watcher: Paused/i })).toBeInTheDocument();
    });
    expect(runsRequests).toBeGreaterThanOrEqual(2);
  });
});
