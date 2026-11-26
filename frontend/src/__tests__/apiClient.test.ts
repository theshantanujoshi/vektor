import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClientError, fetchRuns, verifyHypothesis } from "../api/client";

describe("API client error envelope handling", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("throws structured ApiClientError when backend returns ErrorEnvelope", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({
          error: {
            code: "COMPARABILITY_MISMATCH",
            message: "TAS run cannot be compared to standard run",
          },
        }),
        { status: 422, headers: { "Content-Type": "application/json" } },
      ),
    );

    await expect(verifyHypothesis("hyp_1", ["run_2"])).rejects.toMatchObject({
      name: "ApiClientError",
      status: 422,
      code: "COMPARABILITY_MISMATCH",
      message: "TAS run cannot be compared to standard run",
    } satisfies Partial<ApiClientError>);
  });

  it("passes comparability_key query param cleanly", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ runs: [], comparability_groups: [] }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    await fetchRuns("abc123");
    expect(fetchMock).toHaveBeenCalledWith("/api/runs?comparability_key=abc123", undefined);
  });
});
