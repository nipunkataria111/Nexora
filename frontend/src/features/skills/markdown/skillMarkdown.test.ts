import { describe, expect, it } from "vitest";
import { classifySkillMarkdownLines, parseSkillMarkdown } from "./skillMarkdown";

const SAMPLE = [
  "---",
  "name: PRD Analysis",
  "description: Extract requirements",
  "---",
  "",
  "# PRD Analysis",
  "",
  "## Purpose",
  "Extract requirements",
  "from a PRD.",
  "",
  "## Inputs",
  "- prd_document (Document, required)",
  "- project_context (Text, required)",
  "",
  "```",
  "## Example",
  "- sample",
  "```",
].join("\n");

describe("parseSkillMarkdown", () => {
  it("separates front matter from the body", () => {
    const parsed = parseSkillMarkdown(SAMPLE);
    expect(parsed.frontMatter).toEqual([
      { key: "name", value: "PRD Analysis" },
      { key: "description", value: "Extract requirements" },
    ]);
  });

  it("parses headings, joined paragraphs, lists and code fences", () => {
    const { blocks } = parseSkillMarkdown(SAMPLE);
    expect(blocks).toEqual([
      { kind: "heading", level: 1, text: "PRD Analysis" },
      { kind: "heading", level: 2, text: "Purpose" },
      { kind: "paragraph", text: "Extract requirements from a PRD." },
      { kind: "heading", level: 2, text: "Inputs" },
      {
        kind: "list",
        items: ["prd_document (Document, required)", "project_context (Text, required)"],
      },
      { kind: "code", text: "## Example\n- sample" },
    ]);
  });

  it("treats a document without front matter as body only", () => {
    expect(parseSkillMarkdown("# Title").frontMatter).toEqual([]);
  });

  it("never interprets HTML — it stays literal paragraph text", () => {
    const { blocks } = parseSkillMarkdown("<script>alert(1)</script>");
    expect(blocks).toEqual([{ kind: "paragraph", text: "<script>alert(1)</script>" }]);
  });
});

describe("classifySkillMarkdownLines", () => {
  it("classifies each line for syntax colouring", () => {
    expect(classifySkillMarkdownLines(SAMPLE)).toEqual([
      "front-matter-delimiter",
      "front-matter-entry",
      "front-matter-entry",
      "front-matter-delimiter",
      "plain",
      "heading",
      "plain",
      "heading",
      "plain",
      "plain",
      "plain",
      "heading",
      "list",
      "list",
      "plain",
      "code-fence",
      "code",
      "code",
      "code-fence",
    ]);
  });
});
