import { describe, expect, it } from "vitest";
import { mapLabel } from "../components/displayLabels";

describe("track labels", () => {
  it("distinguishes unnamed tracks and remains stable across views", () => {
    const first = "kFAkAeGS10_LZqazKRtwTClKAWa";
    const second = "86Gl5t02hAzSD7oiiGjzi9p3wN9";
    expect(mapLabel(first, first)).not.toBe(mapLabel(second, second));
    expect(mapLabel(first, first)).toBe(mapLabel(null, first));
    expect(mapLabel(null, first)).not.toBe(mapLabel(null, first.toLowerCase()));
  });

  it("keeps actual names and strips Trackmania formatting", () => {
    expect(mapLabel("$f00Fall 2026 - 03", "uid")).toBe("Fall 2026 - 03");
    expect(mapLabel(null, "")).toBe("Trackmania map");
  });
});
