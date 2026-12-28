export interface FrontMatterEntry {
  key: string;
  value: string;
}

export type MarkdownBlock =
  | { kind: "heading"; level: 1 | 2 | 3; text: string }
  | { kind: "paragraph"; text: string }
  | { kind: "list"; items: string[] }
  | { kind: "code"; text: string };

export interface ParsedSkillMarkdown {
  frontMatter: FrontMatterEntry[];
  blocks: MarkdownBlock[];
}

const FRONT_MATTER_DELIMITER = "---";
const CODE_FENCE = "```";

function splitFrontMatter(lines: string[]): { frontMatterLines: string[]; bodyLines: string[] } {
  if (lines[0]?.trim() !== FRONT_MATTER_DELIMITER)
    return { frontMatterLines: [], bodyLines: lines };
  const closingIndex = lines.findIndex(
    (line, lineIndex) => lineIndex > 0 && line.trim() === FRONT_MATTER_DELIMITER,
  );
  if (closingIndex === -1) return { frontMatterLines: [], bodyLines: lines };
  return {
    frontMatterLines: lines.slice(1, closingIndex),
    bodyLines: lines.slice(closingIndex + 1),
  };
}

function parseFrontMatter(frontMatterLines: string[]): FrontMatterEntry[] {
  return frontMatterLines.flatMap((line) => {
    const separatorIndex = line.indexOf(":");
    if (separatorIndex <= 0) return [];
    return [
      { key: line.slice(0, separatorIndex).trim(), value: line.slice(separatorIndex + 1).trim() },
    ];
  });
}

function parseBlocks(bodyLines: string[]): MarkdownBlock[] {
  const blocks: MarkdownBlock[] = [];
  let paragraphLines: string[] = [];
  let listItems: string[] = [];
  let codeLines: string[] | null = null;

  function flushText() {
    if (paragraphLines.length > 0) {
      blocks.push({ kind: "paragraph", text: paragraphLines.join(" ") });
      paragraphLines = [];
    }
    if (listItems.length > 0) {
      blocks.push({ kind: "list", items: listItems });
      listItems = [];
    }
  }

  bodyLines.forEach((line) => {
    const trimmedLine = line.trim();

    if (codeLines !== null) {
      if (trimmedLine.startsWith(CODE_FENCE)) {
        blocks.push({ kind: "code", text: codeLines.join("\n") });
        codeLines = null;
      } else {
        codeLines.push(line);
      }
      return;
    }
    if (trimmedLine.startsWith(CODE_FENCE)) {
      flushText();
      codeLines = [];
      return;
    }

    const headingMatch = /^(#{1,3})\s+(.*)$/.exec(trimmedLine);
    if (headingMatch) {
      flushText();
      blocks.push({
        kind: "heading",
        level: headingMatch[1].length as 1 | 2 | 3,
        text: headingMatch[2],
      });
      return;
    }
    if (/^[-*]\s+/.test(trimmedLine)) {
      if (paragraphLines.length > 0) flushText();
      listItems.push(trimmedLine.replace(/^[-*]\s+/, ""));
      return;
    }
    if (!trimmedLine) {
      flushText();
      return;
    }
    if (listItems.length > 0) flushText();
    paragraphLines.push(trimmedLine);
  });

  if (codeLines !== null) blocks.push({ kind: "code", text: (codeLines as string[]).join("\n") });
  flushText();
  return blocks;
}

/** Parses a SKILL.md into front matter and renderable blocks. Never produces raw HTML. */
export function parseSkillMarkdown(content: string): ParsedSkillMarkdown {
  const { frontMatterLines, bodyLines } = splitFrontMatter(content.split(/\r?\n/));
  return { frontMatter: parseFrontMatter(frontMatterLines), blocks: parseBlocks(bodyLines) };
}

export type HighlightedLineKind =
  | "front-matter-delimiter"
  | "front-matter-entry"
  | "heading"
  | "code-fence"
  | "code"
  | "list"
  | "plain";

/** Classifies each source line for syntax colouring in the editor. */
export function classifySkillMarkdownLines(content: string): HighlightedLineKind[] {
  const lines = content.split(/\r?\n/);
  const hasFrontMatter = lines[0]?.trim() === FRONT_MATTER_DELIMITER;
  let isInFrontMatter = hasFrontMatter;
  let isInCode = false;

  return lines.map((line, lineIndex) => {
    const trimmedLine = line.trim();
    if (isInFrontMatter) {
      if (trimmedLine === FRONT_MATTER_DELIMITER) {
        if (lineIndex > 0) isInFrontMatter = false;
        return "front-matter-delimiter";
      }
      return "front-matter-entry";
    }
    if (trimmedLine.startsWith(CODE_FENCE)) {
      isInCode = !isInCode;
      return "code-fence";
    }
    if (isInCode) return "code";
    if (/^#{1,6}\s/.test(trimmedLine)) return "heading";
    if (/^[-*]\s+/.test(trimmedLine)) return "list";
    return "plain";
  });
}

/** Front-matter values on one line: newlines collapse to spaces. */
function toFrontMatterValue(value: string): string {
  return value.replace(/\s*\r?\n\s*/g, " ").trim();
}

/**
 * Sets front-matter keys in a SKILL.md, keeping every other key and the body as they are.
 * Adds a front-matter block when the file has none. The backend stores only this file, so the
 * skill's name and description live here.
 */
export function setSkillFrontMatter(content: string, values: Readonly<Record<string, string>>) {
  const lines = content.split(/\r?\n/);
  const { frontMatterLines, bodyLines } = splitFrontMatter(lines);
  const hasFrontMatter = frontMatterLines.length > 0 || lines[0]?.trim() === FRONT_MATTER_DELIMITER;
  const pendingKeys = new Set(Object.keys(values));
  const updatedLines = frontMatterLines.map((line) => {
    const separatorIndex = line.indexOf(":");
    const key = separatorIndex > 0 ? line.slice(0, separatorIndex).trim() : "";
    if (!pendingKeys.has(key)) return line;
    pendingKeys.delete(key);
    return `${key}: ${toFrontMatterValue(values[key])}`;
  });
  const addedLines = [...pendingKeys].map((key) => `${key}: ${toFrontMatterValue(values[key])}`);
  const body = hasFrontMatter ? bodyLines : lines;
  return [
    FRONT_MATTER_DELIMITER,
    ...updatedLines,
    ...addedLines,
    FRONT_MATTER_DELIMITER,
    ...body,
  ].join("\n");
}

/** Reads one front-matter value ("" when absent). */
export function readSkillFrontMatter(content: string, key: string): string {
  return parseSkillMarkdown(content).frontMatter.find((entry) => entry.key === key)?.value ?? "";
}
