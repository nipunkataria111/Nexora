import { describe, expect, it } from "vitest";
import { buildOutputFile, prepareOutput } from "./outputFormat";

describe("prepareOutput", () => {
  it.each([
    ["a heading", "# Summary\nAll good."],
    ["a list", "Findings:\n- first\n- second"],
    ["a numbered list", "1. first\n2. second"],
    ["a table", "| Name | Score |\n| --- | --- |\n| A | 1 |"],
    ["a block quote", "> Note this"],
    ["bold text", "This is **important** to read."],
    ["a link", "See [the docs](https://example.com)."],
    ["a code fence", "Run:\n```sh\nnpm test\n```"],
  ])("treats text with %s as Markdown", (_description, text) => {
    const output = prepareOutput(text);

    expect(output.format).toBe("markdown");
    expect(output.markdown).toBe(text);
    expect(output.text).toBe(text);
  });

  it("keeps text that has no Markdown in it exactly as written", () => {
    const text = "Deploy finished.\nNo issues found - all checks passed (3 of 3).";

    expect(prepareOutput(text)).toEqual({ format: "plain", markdown: "", text });
  });

  it("does not mistake a hyphenated sentence or a lone asterisk for Markdown", () => {
    expect(prepareOutput("well-known - and a * star").format).toBe("plain");
  });

  it("lays out a JSON response as readable code", () => {
    const output = prepareOutput('{"status":"ok","items":[1,2]}');

    expect(output.format).toBe("json");
    expect(output.text).toBe(JSON.stringify({ status: "ok", items: [1, 2] }, null, 2));
    expect(output.markdown).toBe(["```json", output.text, "```"].join("\n"));
  });

  it("treats a JSON array the same way", () => {
    expect(prepareOutput('[{"id":1}]').format).toBe("json");
  });

  it.each(["{}", "[]", "42", '"text"', "null", "{not json}", "[1, 2"])(
    "does not treat %s as a JSON response",
    (text) => {
      expect(prepareOutput(text).format).not.toBe("json");
    },
  );

  it("fences a JSON value that follows a label in otherwise plain text", () => {
    const output = prepareOutput('analysis\n{"score": 3}\n\nsummary\nDone.');

    expect(output.format).toBe("markdown");
    expect(output.markdown).toBe(
      ["analysis", "```json", '{\n  "score": 3\n}', "```", "", "summary", "Done."].join("\n"),
    );
    // What is copied or downloaded is what the workflow returned.
    expect(output.text).toBe('analysis\n{"score": 3}\n\nsummary\nDone.');
  });

  it("leaves JSON inside a code fence as the author wrote it", () => {
    const text = '```json\n{"a":1}\n\n{"b":2}\n```';

    expect(prepareOutput(text).markdown).toBe(text);
  });

  it("uses a longer fence when the JSON itself contains backticks", () => {
    const output = prepareOutput('{"code":"```"}');

    expect(output.markdown.startsWith("````json\n")).toBe(true);
    expect(output.markdown.endsWith("\n````")).toBe(true);
  });

  it("trims spaces padded inside bold markers so they render as bold", () => {
    const output = prepareOutput(
      "1. ** assign owner **: decide who leads.\n2. **Plan**: and **ship** it",
    );

    expect(output.markdown).toBe(
      "1. **assign owner**: decide who leads.\n2. **Plan**: and **ship** it",
    );
    // The copied text is what the workflow returned.
    expect(output.text).toContain("** assign owner **");
  });

  it("does not join two separate bold phrases while repairing", () => {
    const text = "**a** and **b** with `** x **` kept";

    expect(prepareOutput(text).markdown).toBe(text);
  });

  it("leaves bold markers inside a code fence untouched", () => {
    const text = "# T\n```\n** keep **\n```";

    expect(prepareOutput(text).markdown).toBe(text);
  });

  it("ignores the whitespace around the output", () => {
    expect(prepareOutput("\n\n  # Title\n\n").markdown).toBe("# Title");
  });
});

describe("buildOutputFile", () => {
  it.each([
    ["# Title\n- a", "workflow-output.md", "text/markdown"],
    ["Just words.", "workflow-output.txt", "text/plain"],
    ['{"a":1}', "workflow-output.json", "application/json"],
  ])("saves %j as %s", (text, fileName, mimeType) => {
    const output = prepareOutput(text);

    expect(buildOutputFile(output)).toEqual({ fileName, mimeType, content: output.text });
  });
});
