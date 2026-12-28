import { useState } from "react";
import { joinClassNames } from "../../../utils/joinClassNames";
import { MarkdownContent } from "../../aiWorkspace/components/MarkdownContent/MarkdownContent";
import { formatJournalValue } from "../journal/formatJournalValue";
import styles from "./ValueBlock.module.scss";

/** A value longer than this (characters or lines) is clipped until the reader asks for more. */
const CLIP_CHARACTERS = 600;
const CLIP_LINES = 12;

interface ValueBlockProps {
  value: string;
  /** Show the whole value, never clipped; for a value that is the point of the screen. */
  isFull?: boolean;
}

/** JSON objects and arrays, which are shown as code rather than as text. */
function isStructured(text: string): boolean {
  const trimmed = text.trim();
  if (!trimmed.startsWith("{") && !trimmed.startsWith("[")) return false;
  try {
    JSON.parse(trimmed);
    return true;
  } catch {
    return false;
  }
}

/**
 * A recorded input/output value, formatted: agents write Markdown (headings, lists, tables), which
 * is rendered; JSON is pretty-printed as code. Clipped when long, with Show more/less.
 */
export function ValueBlock({ value, isFull = false }: ValueBlockProps) {
  const [isExpanded, setIsExpanded] = useState(false);
  const text = formatJournalValue(value);
  const isLong = !isFull && (text.length > CLIP_CHARACTERS || text.split("\n").length > CLIP_LINES);

  if (!text.trim()) return <p className={styles.empty}>Empty value</p>;

  const isClipped = isLong && !isExpanded;
  return (
    <div className={styles.block}>
      {isStructured(text) ? (
        <pre className={joinClassNames(styles.text, isClipped && styles.clipped)}>{text}</pre>
      ) : (
        <div
          className={joinClassNames(styles.formatted, isClipped && styles.clipped)}
          data-print-unframed
        >
          <MarkdownContent markdown={text} />
        </div>
      )}
      {isLong && (
        <button
          type="button"
          className={styles.toggle}
          aria-expanded={isExpanded}
          onClick={() => setIsExpanded((wasExpanded) => !wasExpanded)}
        >
          {isExpanded ? "Show less" : "Show more"}
        </button>
      )}
    </div>
  );
}
