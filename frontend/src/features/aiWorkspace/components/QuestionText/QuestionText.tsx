import { useMemo } from "react";
import { formatQuestionMarkdown, hasMarkdown } from "../../markdown/readableMarkdown";
import { MarkdownContent } from "../MarkdownContent/MarkdownContent";
import styles from "./QuestionText.module.scss";

/**
 * An agent's question: a plain one-line question in bold; one written in Markdown (a heading,
 * "**Why it matters:**" parts, lists) formatted, each part on its own line.
 */
export function QuestionText({ text }: { text: string }) {
  const markdown = useMemo(() => (hasMarkdown(text) ? formatQuestionMarkdown(text) : null), [text]);
  if (markdown === null) return <strong className={styles.plain}>{text}</strong>;
  return (
    <div className={styles.formatted}>
      <MarkdownContent markdown={markdown} />
    </div>
  );
}
