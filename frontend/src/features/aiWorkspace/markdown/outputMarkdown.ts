/**
 * The markdown agents answer in (headings, lists, tables, code, bold), as blocks to render with
 * React. Nothing is ever turned into HTML, so an agent's output can't inject markup.
 */

import { formatYamlBlocks } from "./readableMarkdown";

export type InlinePart =
  | { kind: "text"; text: string }
  | { kind: "strong"; text: string }
  | { kind: "emphasis"; text: string }
  | { kind: "code"; text: string };

export type OutputBlock =
  | { kind: "heading"; level: 1 | 2 | 3 | 4; text: string }
  | { kind: "paragraph"; text: string }
  | { kind: "list"; ordered: boolean; items: Array<{ text: string; depth: number }> }
  | { kind: "table"; header: string[]; rows: string[][] }
  | { kind: "code"; text: string }
  | { kind: "rule" };

const CODE_FENCE = "```";
const LIST_ITEM = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;
const TABLE_SEPARATOR = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;

function splitTableRow(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  return trimmed.split("|").map((cell) => cell.trim());
}

function isTableRow(line: string): boolean {
  return line.trim().startsWith("|") || (line.includes("|") && line.trim().endsWith("|"));
}

export function parseOutputMarkdown(content: string): OutputBlock[] {
  // YAML an agent wrote as code reads as labelled lists.
  const lines = formatYamlBlocks(content).replace(/\r\n/g, "\n").split("\n");
  const blocks: OutputBlock[] = [];
  let paragraph: string[] = [];

  const flushParagraph = () => {
    if (paragraph.length > 0) blocks.push({ kind: "paragraph", text: paragraph.join(" ") });
    paragraph = [];
  };

  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index];
    const trimmed = line.trim();

    if (trimmed.startsWith(CODE_FENCE)) {
      flushParagraph();
      const code: string[] = [];
      index += 1;
      while (index < lines.length && !lines[index].trim().startsWith(CODE_FENCE)) {
        code.push(lines[index]);
        index += 1;
      }
      blocks.push({ kind: "code", text: code.join("\n") });
      continue;
    }

    if (!trimmed) {
      flushParagraph();
      continue;
    }

    const heading = /^(#{1,6})\s+(.*)$/.exec(trimmed);
    if (heading) {
      flushParagraph();
      const level = Math.min(heading[1].length, 4) as 1 | 2 | 3 | 4;
      blocks.push({ kind: "heading", level, text: heading[2].replace(/\s+#+\s*$/, "") });
      continue;
    }

    if (/^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      flushParagraph();
      blocks.push({ kind: "rule" });
      continue;
    }

    // A table: a header row, a separator row, then body rows.
    if (isTableRow(line) && index + 1 < lines.length && TABLE_SEPARATOR.test(lines[index + 1])) {
      flushParagraph();
      const header = splitTableRow(line);
      const rows: string[][] = [];
      index += 2;
      while (index < lines.length && lines[index].trim() && isTableRow(lines[index])) {
        const cells = splitTableRow(lines[index]);
        rows.push(header.map((_, column) => cells[column] ?? ""));
        index += 1;
      }
      index -= 1;
      blocks.push({ kind: "table", header, rows });
      continue;
    }

    const listItem = LIST_ITEM.exec(line);
    if (listItem) {
      flushParagraph();
      const ordered = /\d/.test(listItem[2]);
      const items: Array<{ text: string; depth: number }> = [];
      while (index < lines.length) {
        const item = LIST_ITEM.exec(lines[index]);
        if (item) {
          items.push({ text: item[3].trim(), depth: Math.min(Math.floor(item[1].length / 2), 3) });
        } else if (lines[index].trim() && /^\s{2,}/.test(lines[index]) && items.length > 0) {
          // An indented continuation line belongs to the item above.
          items[items.length - 1].text += ` ${lines[index].trim()}`;
        } else {
          break;
        }
        index += 1;
      }
      index -= 1;
      blocks.push({ kind: "list", ordered, items });
      continue;
    }

    paragraph.push(trimmed);
  }
  flushParagraph();
  return blocks;
}

/** `**bold**`, `*emphasis*` / `_emphasis_` and `` `code` `` within a line. */
export function parseInline(text: string): InlinePart[] {
  const parts: InlinePart[] = [];
  const pattern = /(\*\*([^*]+)\*\*|__([^_]+)__|`([^`]+)`|\*([^*\s][^*]*)\*|_([^_\s][^_]*)_)/g;
  let last = 0;
  for (let match = pattern.exec(text); match; match = pattern.exec(text)) {
    if (match.index > last) parts.push({ kind: "text", text: text.slice(last, match.index) });
    if (match[2] ?? match[3]) parts.push({ kind: "strong", text: match[2] ?? match[3] });
    else if (match[4]) parts.push({ kind: "code", text: match[4] });
    else parts.push({ kind: "emphasis", text: match[5] ?? match[6] });
    last = match.index + match[0].length;
  }
  if (last < text.length) parts.push({ kind: "text", text: text.slice(last) });
  return parts;
}
