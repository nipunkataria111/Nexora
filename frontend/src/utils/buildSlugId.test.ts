import { describe, expect, it } from "vitest";
import { buildSlugId } from "./buildSlugId";

describe("buildSlugId", () => {
  it("slugs the name and appends the suffix", () => {
    expect(buildSlugId("  Claims Automation & Triage!  ", "project", "a1b2c3")).toBe(
      "claims-automation-triage-a1b2c3",
    );
  });

  it("falls back to the prefix when the name has no usable characters", () => {
    expect(buildSlugId("###", "agent", "x9")).toBe("agent-x9");
  });
});
