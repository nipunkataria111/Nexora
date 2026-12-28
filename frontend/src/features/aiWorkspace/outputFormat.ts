/** How a workflow's output text is best presented. Decided from the content alone. */
export type OutputFormat = "json" | "markdown" | "plain";

/** What the person gets when they download an output. */
export interface OutputFile {
  fileName: string;
  mimeType: string;
  content: string;
}

export interface PreparedOutput {
  format: OutputFormat;
  /** Markdown ready to render; empty for plain text, which is shown exactly as it came. */
  markdown: string;
  /** The text to copy or download: the original, with JSON laid out readably. */
  text: string;
}

const MIN_FENCE_LENGTH = 3;
const JSON_START = /^\s*[{[]/;

/** Constructs that only Markdown gives meaning to; text without any is shown as written. */
const MARKDOWN_SIGNALS: readonly RegExp[] = [
  /^\s{0,3}#{1,6}\s+\S/m,
  /^\s{0,3}(`{3,}|~{3,})/m,
  /^\s{0,3}>\s?\S/m,
  /^\s{0,3}([-*+]|\d{1,9}[.)])\s+\S/m,
  /^\s*\|.+\|\s*$/m,
  /^\s{0,3}([-*_])(\s*\1){2,}\s*$/m,
  /\*\*[^*\n]+\*\*/,
  /__[^_\n]+__/,
  /\[[^\]\n]+\]\([^)\s]+\)/,
  /`[^`\n]+`/,
];

const OUTPUT_FILES: Readonly<Record<OutputFormat, Omit<OutputFile, "content">>> = {
  json: { fileName: "workflow-output.json", mimeType: "application/json" },
  markdown: { fileName: "workflow-output.md", mimeType: "text/markdown" },
  plain: { fileName: "workflow-output.txt", mimeType: "text/plain" },
};

/** The parsed value when `text` is a JSON object or array with content; null for anything else. */
function parseJsonContainer(text: string): object | null {
  if (!JSON_START.test(text)) return null;
  let parsedValue: unknown;
  try {
    parsedValue = JSON.parse(text);
  } catch {
    return null;
  }
  if (typeof parsedValue !== "object" || parsedValue === null) return null;
  return Object.keys(parsedValue).length > 0 ? parsedValue : null;
}

/** A fenced code block whose fence cannot be closed early by backticks inside `code`. */
function fenceCode(code: string, language: string): string {
  const longestBacktickRun = Math.max(0, ...(code.match(/`+/g) ?? []).map((run) => run.length));
  const fence = "`".repeat(Math.max(MIN_FENCE_LENGTH, longestBacktickRun + 1));
  return `${fence}${language}\n${code}\n${fence}`;
}

function isFenceLine(line: string): boolean {
  return /^\s{0,3}(`{3,}|~{3,})/.test(line);
}

/**
 * Models often pad bold text with spaces inside the markers ("** Title**"), which Markdown does
 * not treat as bold, so the asterisks would show. The padding is trimmed; code is left alone.
 */
function repairPaddedEmphasis(markdown: string): string {
  let isInsideFence = false;
  return markdown
    .split("\n")
    .map((line) => {
      if (isFenceLine(line)) {
        isInsideFence = !isInsideFence;
        return line;
      }
      if (isInsideFence) return line;
      return line
        .split(/(`[^`]*`)/)
        .map((segment) =>
          segment.startsWith("`")
            ? segment
            : segment.replace(/\*\*([^*\n]+)\*\*/g, (match, boldText: string) =>
                boldText.trim() ? `**${boldText.trim()}**` : match,
              ),
        )
        .join("");
    })
    .join("\n");
}

/**
 * Wraps JSON that sits unfenced inside other text, such as a variable's name followed by its
 * JSON value, in a code fence so it is laid out as code instead of being run together as prose.
 * Only a whole blank-line-separated block that ends in valid JSON is wrapped.
 */
function fenceEmbeddedJson(text: string): string {
  const lines = text.split(/\r?\n/);
  const outputLines: string[] = [];
  let blockLines: string[] = [];
  let isInsideFence = false;

  function flushBlock() {
    const jsonStartIndex = blockLines.findIndex(
      (line, lineIndex) =>
        JSON_START.test(line) && parseJsonContainer(blockLines.slice(lineIndex).join("\n")),
    );
    if (jsonStartIndex === -1) {
      outputLines.push(...blockLines);
    } else {
      const parsedJson = parseJsonContainer(blockLines.slice(jsonStartIndex).join("\n"));
      outputLines.push(
        ...blockLines.slice(0, jsonStartIndex),
        fenceCode(JSON.stringify(parsedJson, null, 2), "json"),
      );
    }
    blockLines = [];
  }

  lines.forEach((line) => {
    if (isFenceLine(line)) {
      if (!isInsideFence) flushBlock();
      isInsideFence = !isInsideFence;
      outputLines.push(line);
    } else if (isInsideFence) {
      outputLines.push(line);
    } else if (line.trim() === "") {
      flushBlock();
      outputLines.push(line);
    } else {
      blockLines.push(line);
    }
  });
  flushBlock();
  return outputLines.join("\n");
}

/**
 * Works out how to present a workflow's output: JSON is laid out as code, text that uses
 * Markdown is rendered as Markdown, anything else is kept exactly as written.
 */
export function prepareOutput(rawText: string): PreparedOutput {
  const trimmedText = rawText.trim();
  const wholeJson = parseJsonContainer(trimmedText);
  if (wholeJson) {
    const formattedJson = JSON.stringify(wholeJson, null, 2);
    return { format: "json", markdown: fenceCode(formattedJson, "json"), text: formattedJson };
  }

  const markdown = repairPaddedEmphasis(fenceEmbeddedJson(trimmedText));
  const isMarkdown = MARKDOWN_SIGNALS.some((signal) => signal.test(markdown));
  return {
    format: isMarkdown ? "markdown" : "plain",
    markdown: isMarkdown ? markdown : "",
    text: trimmedText,
  };
}

export function buildOutputFile(output: PreparedOutput): OutputFile {
  return { ...OUTPUT_FILES[output.format], content: output.text };
}
