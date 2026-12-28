import { describe, expect, it } from "vitest";
import {
  formatQuestionMarkdown,
  formatYamlBlocks,
  hasMarkdown,
  yamlToMarkdown,
} from "./readableMarkdown";

const BLUEPRINT_YAML = [
  "# §1 Problem Statement",
  "- field_id: S1.F1",
  '  section: "§1 Problem Statement"',
  '  field: "Problem"',
  "  beyond:",
  '    - "Quantify pain (₹, time, volume)"',
  "    - \"Clear 'why now' trigger evidenced\"",
  "  notes: |",
  "    Seed only,",
  "    to verify.",
].join("\n");

describe("yamlToMarkdown", () => {
  it("turns comments into headings, keys into labels and nesting into nested items", () => {
    expect(yamlToMarkdown(BLUEPRINT_YAML)).toBe(
      [
        "#### §1 Problem Statement",
        "",
        "- **Field id:** S1.F1",
        "  - **Section:** §1 Problem Statement",
        "  - **Field:** Problem",
        "  - **Beyond:**",
        "    - Quantify pain (₹, time, volume)",
        "    - Clear 'why now' trigger evidenced",
        "  - **Notes:** Seed only, to verify.",
      ].join("\n"),
    );
  });
});

describe("formatYamlBlocks", () => {
  it("rewrites ```yaml and unlabelled YAML blocks, and leaves other code alone", () => {
    const markdown = [
      "Intro",
      "```yaml",
      "owner: Founder",
      "```",
      "```",
      "status: draft",
      "```",
      "```python",
      "status: str = 'draft'",
      "```",
      "```",
      "npm run build",
      "```",
    ].join("\n");

    const formatted = formatYamlBlocks(markdown);

    expect(formatted).toContain("- **Owner:** Founder");
    expect(formatted).toContain("- **Status:** draft");
    expect(formatted).toContain("```python\nstatus: str = 'draft'\n```");
    expect(formatted).toContain("```\nnpm run build\n```");
  });
});

describe("formatQuestionMarkdown", () => {
  it("puts a one-line briefing's heading and labelled parts on lines of their own", () => {
    const question =
      "### OQ-01 — Who is the sponsor? (§3, §4) **Question:** Who decides? **Why it matters:** Many owners are “TBD”. ### OQ-02 — Budget? **Question:** How much?";

    expect(formatQuestionMarkdown(question)).toBe(
      [
        "### OQ-01 — Who is the sponsor? (§3, §4)",
        "**Question:** Who decides?",
        "**Why it matters:** Many owners are “TBD”.",
        "### OQ-02 — Budget?",
        "**Question:** How much?",
      ].join("\n\n"),
    );
  });

  it("tells plain questions from Markdown", () => {
    expect(hasMarkdown("Who is your initial target customer channel?")).toBe(false);
    expect(hasMarkdown("Is C# or # of units fine?")).toBe(false);
    expect(hasMarkdown("### OQ-01 — Who? **Question:** Who decides?")).toBe(true);
  });
});
