import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { RunReferenceAction } from "../components/RunReferenceAction";
import type { RunSummaryDTO } from "../types/vektor";

const run = { run_id: "fresh-lap", is_reference: false, curation_status: "active" } as RunSummaryDTO;

function renderAction(initial = run) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  function CurrentRun() {
    const current = useQuery({ queryKey: ["runs"], queryFn: async () => {
      const response = await fetch("/api/runs");
      return await response.json() as RunSummaryDTO;
    }, initialData: initial, staleTime: Infinity });
    return <RunReferenceAction run={current.data} />;
  }
  render(<QueryClientProvider client={client}><CurrentRun /></QueryClientProvider>);
  return client;
}

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("sets and removes a reference and refreshes run and comparison queries", async () => {
  let saved = false;
  const requests: boolean[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input).endsWith("/reference")) {
      saved = JSON.parse(String(init?.body)).is_reference;
      requests.push(saved);
      return new Response(JSON.stringify({ run_id: run.run_id, is_reference: saved }));
    }
    return new Response(JSON.stringify({ ...run, is_reference: saved }));
  }));
  const client = renderAction();
  const invalidate = vi.spyOn(client, "invalidateQueries");
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Set as reference" }));
  expect(await screen.findByRole("button", { name: "Remove reference" })).toHaveAttribute("aria-pressed", "true");
  expect(await screen.findByText(/Reference set/)).toBeInTheDocument();
  expect(invalidate).toHaveBeenCalledWith({ queryKey: ["projection"] });
  await user.click(screen.getByRole("button", { name: "Remove reference" }));
  await waitFor(() => expect(requests).toEqual([true, false]));
  expect(await screen.findByRole("button", { name: "Set as reference" })).toHaveAttribute("aria-pressed", "false");
});

it("shows a recoverable failure without changing the reference status", async () => {
  vi.stubGlobal("fetch", vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => init?.method === "POST"
    ? new Response(JSON.stringify({ detail: "Reference is still cited" }), { status: 409 })
    : new Response(JSON.stringify(run))));
  renderAction();
  await userEvent.setup().click(screen.getByRole("button", { name: "Set as reference" }));
  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Set as reference" })).toBeEnabled();
  expect(screen.getByRole("button", { name: "Set as reference" })).toHaveAttribute("aria-pressed", "false");
});

it("disables the action while a run is being deleted", () => {
  renderAction({ ...run, curation_status: "deleting" });
  expect(screen.getByRole("button", { name: "Set as reference" })).toBeDisabled();
});
