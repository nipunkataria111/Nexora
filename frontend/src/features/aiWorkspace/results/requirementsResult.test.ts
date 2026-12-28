import { describe, expect, it } from "vitest";
import {
  buildRequirementsCsv,
  parseRequirementsResult,
  summarizeRequirements,
} from "./requirementsResult";

const VALID = {
  title: "Requirements summary",
  requirements: [
    { id: "REQ-01", text: "Members submit claims.", priority: "High", flags: [] },
    { id: "REQ-02", text: "Duplicates are routed.", priority: "Medium", flags: ["Gap"] },
  ],
};

describe("parseRequirementsResult", () => {
  it("reads the proposed JSON shape and derives a summary when the data has none", () => {
    const result = parseRequirementsResult(JSON.stringify(VALID));

    expect(result?.title).toBe("Requirements summary");
    expect(result?.requirements).toHaveLength(2);
    expect(result?.summary).toBe("2 requirements · 1 flagged");
  });

  it("uses the summary and title the data carries", () => {
    const result = parseRequirementsResult(
      JSON.stringify({ ...VALID, summary: "5 requirements · 2 gaps flagged", title: "Results" }),
    );

    expect(result).toMatchObject({ title: "Results", summary: "5 requirements · 2 gaps flagged" });
  });

  it.each([
    ["plain text", "The PRD describes claims."],
    ["a JSON object without requirements", '{"answer":"yes"}'],
    ["an empty list", '{"requirements":[]}'],
    ["a record without text", '{"requirements":[{"id":"REQ-01"}]}'],
    ["broken JSON", '{"requirements":['],
  ])("leaves %s as an ordinary text result", (_name, text) => {
    expect(parseRequirementsResult(text)).toBeNull();
  });

  it("rejects a list where any record is invalid, so a partial table is never shown", () => {
    const text = JSON.stringify({ requirements: [VALID.requirements[0], { id: "REQ-9" }] });

    expect(parseRequirementsResult(text)).toBeNull();
  });
});

describe("summarizeRequirements", () => {
  it("counts requirements and flagged ones", () => {
    expect(summarizeRequirements(VALID.requirements)).toBe("2 requirements · 1 flagged");
    expect(summarizeRequirements(VALID.requirements.slice(0, 1))).toBe("1 requirement");
  });
});

describe("buildRequirementsCsv", () => {
  it("writes a header and one row per requirement", () => {
    expect(buildRequirementsCsv(VALID.requirements).split("\r\n")).toEqual([
      "ID,Requirement,Priority,Flags",
      "REQ-01,Members submit claims.,High,",
      "REQ-02,Duplicates are routed.,Medium,Gap",
    ]);
  });

  it("quotes commas, quotes and line breaks, and neutralizes spreadsheet formulas", () => {
    const csv = buildRequirementsCsv([
      { id: "REQ-1", text: 'Say "hi", then\nleave', priority: "=HIGH", flags: ["A", "B"] },
    ]);

    expect(csv).toContain('"Say ""hi"", then\nleave"');
    expect(csv).toContain("'=HIGH");
    expect(csv).toContain("A; B");
  });
});
