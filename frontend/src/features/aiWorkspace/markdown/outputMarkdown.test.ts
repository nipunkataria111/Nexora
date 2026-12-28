import { describe, expect, it } from "vitest";
import { parseInline, parseOutputMarkdown } from "./outputMarkdown";

/** Part of a real agent answer from the stream. */
const PROBLEM_ANALYSIS = [
  "# Problem Analysis",
  "",
  "## Problem Statement",
  "College students are experiencing challenges in locating internship opportunities.",
  "",
  "## Scope & Assumptions",
  "- **In Scope**:",
  "  - Challenges faced by students in searching for internships.",
  "  ",
  "- **Out of Scope**:",
  "  - Specific technologies or platforms.",
  "",
  "## Root Causes",
  "",
  "| Cause                                      | Evidence                              | Confidence      |",
  "|--------------------------------------------|--------------------------------------|-----------------|",
  "| Limited accessibility to internship resources | Students are searching multiple platforms and contacts | Confirmed       |",
  "| Inadequate resume-building skills          | Students struggle with resume preparation | Confirmed       |",
  "",
  "## Open Questions",
  "1. What demographics are most affected?",
  "2. Are existing resources sufficient?",
].join("\n");

describe("parseOutputMarkdown", () => {
  it("reads an agent's answer into headings, lists and tables", () => {
    expect(parseOutputMarkdown(PROBLEM_ANALYSIS)).toEqual([
      { kind: "heading", level: 1, text: "Problem Analysis" },
      { kind: "heading", level: 2, text: "Problem Statement" },
      {
        kind: "paragraph",
        text: "College students are experiencing challenges in locating internship opportunities.",
      },
      { kind: "heading", level: 2, text: "Scope & Assumptions" },
      {
        kind: "list",
        ordered: false,
        items: [
          { text: "**In Scope**:", depth: 0 },
          { text: "Challenges faced by students in searching for internships.", depth: 1 },
        ],
      },
      {
        kind: "list",
        ordered: false,
        items: [
          { text: "**Out of Scope**:", depth: 0 },
          { text: "Specific technologies or platforms.", depth: 1 },
        ],
      },
      { kind: "heading", level: 2, text: "Root Causes" },
      {
        kind: "table",
        header: ["Cause", "Evidence", "Confidence"],
        rows: [
          [
            "Limited accessibility to internship resources",
            "Students are searching multiple platforms and contacts",
            "Confirmed",
          ],
          [
            "Inadequate resume-building skills",
            "Students struggle with resume preparation",
            "Confirmed",
          ],
        ],
      },
      { kind: "heading", level: 2, text: "Open Questions" },
      {
        kind: "list",
        ordered: true,
        items: [
          { text: "What demographics are most affected?", depth: 0 },
          { text: "Are existing resources sufficient?", depth: 0 },
        ],
      },
    ]);
  });

  it("keeps code blocks as they are", () => {
    expect(parseOutputMarkdown("```\n# not a heading\n| a |\n```")).toEqual([
      { kind: "code", text: "# not a heading\n| a |" },
    ]);
  });
});

describe("parseInline", () => {
  it("finds bold, emphasis and code", () => {
    expect(parseInline("**In Scope**: see `rag_search` and *notes*")).toEqual([
      { kind: "strong", text: "In Scope" },
      { kind: "text", text: ": see " },
      { kind: "code", text: "rag_search" },
      { kind: "text", text: " and " },
      { kind: "emphasis", text: "notes" },
    ]);
  });
});
