import { describe, expect, it } from "vitest";
import { buildRunOutputText } from "./buildRunOutputText";

describe("buildRunOutputText", () => {
  it("is empty when the run has no output", () => {
    expect(buildRunOutputText([])).toBe("");
  });

  it("gives a single result as it is, without its label", () => {
    expect(buildRunOutputText([{ label: "Analyst", text: "# Final answer" }])).toBe(
      "# Final answer",
    );
  });

  it("lays out a JSON result as it is shown", () => {
    expect(buildRunOutputText([{ label: "Analyst", text: '{"a":1}' }])).toBe('{\n  "a": 1\n}');
  });

  it("puts each of several results under its label, in order", () => {
    expect(
      buildRunOutputText([
        { label: "Analyst", text: "First" },
        { label: "Writer", text: "Second" },
      ]),
    ).toBe("## Analyst\n\nFirst\n\n## Writer\n\nSecond");
  });
});
