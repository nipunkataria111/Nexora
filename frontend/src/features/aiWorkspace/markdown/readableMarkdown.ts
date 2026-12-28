/**
 * Makes an agent's text readable before it is rendered as Markdown: YAML the agent wrote as code
 * is shown as labelled, nested lists, and questions written on one line get their headings and
 * "**Label:**" parts on lines of their own.
 */

const FENCE = /^(\s*)(`{3,}|~{3,})\s*([\w+-]*)\s*$/;
const YAML_LANGUAGES = new Set(["yaml", "yml"]);
const YAML_KEY = /^([A-Za-z_][\w .-]{0,60}):(?:\s+(.*))?$/;
const YAML_LINE = /^\s*(#.*|-(\s.*)?|[A-Za-z_][\w .-]{0,60}:(\s.*)?)$/;

/** `"text"` / `'text'` as text; other values as written. */
function readScalar(value: string): string {
  const trimmed = value.trim();
  if (trimmed.length >= 2 && trimmed.startsWith('"') && trimmed.endsWith('"')) {
    return trimmed.slice(1, -1).replace(/\\"/g, '"').replace(/\\n/g, " ");
  }
  if (trimmed.length >= 2 && trimmed.startsWith("'") && trimmed.endsWith("'")) {
    return trimmed.slice(1, -1).replace(/''/g, "'");
  }
  return trimmed;
}

/** `field_id` → "Field id". */
export function humanizeKey(key: string): string {
  const words = key.replace(/[_-]+/g, " ").trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function indentOf(line: string): number {
  return line.length - line.trimStart().length;
}

/** Whether a code block without a language is YAML: every line a key, list item or comment. */
function looksLikeYaml(lines: readonly string[]): boolean {
  const content = lines.filter((line) => line.trim());
  return (
    content.length > 0 &&
    content.every((line) => YAML_LINE.test(line)) &&
    content.some((line) => YAML_KEY.test(line.trim().replace(/^-\s+/, "")))
  );
}

/**
 * YAML as Markdown: comments become headings, keys bold labels, and nesting nested list items.
 * Block scalars (`key: |`) are joined into their key's line.
 */
export function yamlToMarkdown(yaml: string): string {
  const lines = yaml.replace(/\r\n?/g, "\n").split("\n");
  const indents = [...new Set(lines.filter((line) => line.trim()).map(indentOf))].sort(
    (left, right) => left - right,
  );
  const depthOf = (indent: number) => Math.max(indents.indexOf(indent), 0);
  const output: string[] = [];

  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index];
    const trimmed = line.trim();
    if (!trimmed) continue;
    const indent = indentOf(line);

    if (trimmed.startsWith("#")) {
      const comment = trimmed.replace(/^#+\s*/, "");
      if (comment) output.push("", `#### ${comment}`, "");
      continue;
    }

    let depth = depthOf(indent);
    let body = trimmed;
    if (body === "-" || body.startsWith("- ")) body = body.slice(1).trim();
    // "- key: value" opens an item whose other keys sit one level in.
    const key = YAML_KEY.exec(body);
    let text: string;
    if (key) {
      let value = key[2] ?? "";
      if (/^[|>][+-]?$/.test(value.trim())) {
        const folded: string[] = [];
        while (
          index + 1 < lines.length &&
          (!lines[index + 1].trim() || indentOf(lines[index + 1]) > indent)
        ) {
          index += 1;
          if (lines[index].trim()) folded.push(lines[index].trim());
        }
        value = folded.join(" ");
      } else {
        value = readScalar(value);
      }
      text = value ? `**${humanizeKey(key[1])}:** ${value}` : `**${humanizeKey(key[1])}:**`;
    } else {
      text = readScalar(body);
    }
    if (!text) continue;
    depth = Math.min(depth, 3);
    output.push(`${"  ".repeat(depth)}- ${text}`);
  }
  return output
    .join("\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

/** Rewrites code blocks that hold YAML (```yaml, or unlabelled YAML) as readable Markdown. */
export function formatYamlBlocks(markdown: string): string {
  if (!markdown.includes("```") && !markdown.includes("~~~")) return markdown;
  const lines = markdown.replace(/\r\n?/g, "\n").split("\n");
  const output: string[] = [];
  for (let index = 0; index < lines.length; index += 1) {
    const opening = FENCE.exec(lines[index]);
    if (!opening) {
      output.push(lines[index]);
      continue;
    }
    const [, , fence, language] = opening;
    const body: string[] = [];
    let closingIndex = index + 1;
    while (closingIndex < lines.length && !lines[closingIndex].trim().startsWith(fence)) {
      body.push(lines[closingIndex]);
      closingIndex += 1;
    }
    const isYaml = YAML_LANGUAGES.has(language.toLowerCase()) || (!language && looksLikeYaml(body));
    if (isYaml && closingIndex < lines.length) {
      output.push("", yamlToMarkdown(body.join("\n")), "");
    } else {
      output.push(...lines.slice(index, Math.min(closingIndex + 1, lines.length)));
    }
    index = closingIndex;
  }
  return output.join("\n");
}

const MARKDOWN_SIGNS = /^#{1,6}\s|\s#{2,6}\s|\*\*[^*]+\*\*|`|\n|^\s*[-*]\s|\[[^\]]+\]\(/m;

/** Whether text uses Markdown (headings, bold, lists, code, links, line breaks). */
export function hasMarkdown(text: string): boolean {
  return MARKDOWN_SIGNS.test(text);
}

/**
 * A question as readable Markdown. Agents often send a whole briefing on one line
 * ("### OQ-01 — … **Question:** … **Why it matters:** …"): each heading and each bold label that
 * ends in a colon starts a new paragraph.
 */
export function formatQuestionMarkdown(text: string): string {
  return (
    formatYamlBlocks(text)
      .replace(/\r\n?/g, "\n")
      // "## " or deeper mid-line (a lone "#" is too often just text, as in "# of units").
      .replace(/[ \t]+(#{2,6}\s)/g, "\n\n$1")
      .replace(/([^\n])[ \t]+(\*\*[^*\n]{1,60}:\*\*)/g, "$1\n\n$2")
      .trim()
  );
}
