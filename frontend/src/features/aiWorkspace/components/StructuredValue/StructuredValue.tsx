import { useMemo, useState } from "react";
import { isObject } from "../../../../utils/guards";
import { hasMarkdown, humanizeKey } from "../../markdown/readableMarkdown";
import { MarkdownContent } from "../MarkdownContent/MarkdownContent";
import styles from "./StructuredValue.module.scss";

/** Deeper than this, a value is shown as JSON: readable enough, and the layout stays flat. */
const MAX_DEPTH = 4;

/** JSON text as its value (also JSON encoded once more as a string); null when it isn't JSON. */
function parseJson(text: string): unknown {
  const trimmed = text.trim();
  if (!/^[[{"]/.test(trimmed)) return null;
  try {
    const parsed: unknown = JSON.parse(trimmed);
    if (typeof parsed === "string") return parseJson(parsed) ?? null;
    return Array.isArray(parsed) || isObject(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

/** Nothing worth a row: null, empty text, an empty list or object. */
function isEmpty(value: unknown): boolean {
  if (value === null || value === undefined) return true;
  if (typeof value === "string") return value.trim() === "";
  if (Array.isArray(value)) return value.every(isEmpty);
  if (isObject(value)) return Object.values(value).every(isEmpty);
  return false;
}

function isSafeUrl(text: string): boolean {
  return /^https?:\/\/\S+$/i.test(text.trim());
}

function TextValue({ text }: { text: string }) {
  if (isSafeUrl(text)) {
    return (
      <a className={styles.link} href={text.trim()} target="_blank" rel="noopener noreferrer">
        {text.trim()}
      </a>
    );
  }
  // Text that holds JSON (e.g. a tool's result passed on as a string) is shown structured too.
  const nested = parseJson(text);
  if (nested !== null) return <ValueView value={nested} depth={1} />;
  if (hasMarkdown(text)) {
    return (
      <div className={styles.markdown}>
        <MarkdownContent markdown={text} />
      </div>
    );
  }
  return <span className={styles.text}>{text}</span>;
}

/** A list entry with a `title` and a `url` (a search result): the title links to the page. */
function readLinkedTitle(value: Record<string, unknown>): { title: string; url: string } | null {
  const { title, url } = value;
  if (typeof title !== "string" || typeof url !== "string" || !isSafeUrl(url)) return null;
  return { title: title.trim() || url, url: url.trim() };
}

function ObjectView({ value, depth }: { value: Record<string, unknown>; depth: number }) {
  const linked = readLinkedTitle(value);
  const entries = Object.entries(value).filter(
    ([key, entry]) => !isEmpty(entry) && !(linked && (key === "title" || key === "url")),
  );
  return (
    <div className={styles.object}>
      {linked && (
        <a className={styles.title} href={linked.url} target="_blank" rel="noopener noreferrer">
          {linked.title}
        </a>
      )}
      {entries.length > 0 && (
        <dl className={styles.fields}>
          {entries.map(([key, entry]) => (
            <div key={key} className={styles.field}>
              <dt>{humanizeKey(key)}</dt>
              <dd>
                <ValueView value={entry} depth={depth + 1} />
              </dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}

function ValueView({ value, depth }: { value: unknown; depth: number }) {
  if (typeof value === "string") return <TextValue text={value} />;
  if (typeof value === "number" || typeof value === "boolean") {
    return <span className={styles.text}>{String(value)}</span>;
  }
  if (depth > MAX_DEPTH) return <pre className={styles.raw}>{JSON.stringify(value, null, 2)}</pre>;
  if (Array.isArray(value)) {
    const items = value.filter((item) => !isEmpty(item));
    if (items.every((item) => typeof item !== "object")) {
      return <span className={styles.text}>{items.map(String).join(", ")}</span>;
    }
    return (
      <ol className={styles.list}>
        {items.map((item, index) => (
          // Recorded values never reorder.
          <li key={index}>
            <ValueView value={item} depth={depth + 1} />
          </li>
        ))}
      </ol>
    );
  }
  if (isObject(value)) return <ObjectView value={value} depth={depth} />;
  return null;
}

/**
 * A tool call's arguments or result, readable: JSON as labelled fields (a list of search results
 * as linked titles with their details), Markdown in a value formatted, and anything else as
 * written. "Show raw" shows the recorded value as JSON (or text).
 */
export function StructuredValue({ text, label }: { text: string; label: string }) {
  const [isRaw, setIsRaw] = useState(false);
  const parsed = useMemo(() => parseJson(text), [text]);
  const isFormatted = parsed !== null || hasMarkdown(text);

  return (
    <div className={styles.value}>
      {isFormatted && (
        <button
          type="button"
          className={styles.toggle}
          aria-pressed={isRaw}
          aria-label={isRaw ? `Show ${label} formatted` : `Show ${label} raw`}
          onClick={() => setIsRaw((wasRaw) => !wasRaw)}
        >
          {isRaw ? "Show formatted" : "Show raw"}
        </button>
      )}
      <div className={styles.body}>
        {isRaw || !isFormatted ? (
          <pre className={styles.raw}>
            {parsed !== null ? JSON.stringify(parsed, null, 2) : text}
          </pre>
        ) : parsed !== null ? (
          <ValueView value={parsed} depth={0} />
        ) : (
          <TextValue text={text} />
        )}
      </div>
    </div>
  );
}
