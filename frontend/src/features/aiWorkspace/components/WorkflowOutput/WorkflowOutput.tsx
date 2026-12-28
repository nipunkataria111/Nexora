import { useId, useMemo, useRef, useState } from "react";
import { Button } from "../../../../components/Button";
import { DownloadMenu } from "../../../../components/DownloadMenu";
import { Icon } from "../../../../components/Icon";
import { joinClassNames } from "../../../../utils/joinClassNames";
import { useIsClipped } from "../../hooks/useIsClipped";
import { useOutputDownload } from "../../hooks/useOutputDownload";
import { prepareOutput } from "../../outputFormat";
import { CopyButton } from "../CopyButton/CopyButton";
import { MarkdownContent } from "../MarkdownContent/MarkdownContent";
import styles from "./WorkflowOutput.module.scss";

interface WorkflowOutputProps {
  text: string;
  tone?: "default" | "error";
  /**
   * Present the text as a workflow's result: in a card with its format and the Copy and Download
   * (PDF or the output's own format) actions, and folded when long. Without it the text is a plain message, as for a notice or
   * an error.
   */
  isResult?: boolean;
}

/**
 * What the assistant said, presented to suit its content: Markdown is rendered, JSON is laid out
 * as code and plain text is kept exactly as written. It knows nothing about which workflow
 * produced the text.
 */
export function WorkflowOutput({ text, tone = "default", isResult = false }: WorkflowOutputProps) {
  const output = useMemo(() => prepareOutput(text), [text]);
  const bodyId = useId();
  const printableRef = useRef<HTMLDivElement>(null);
  const [isExpanded, setIsExpanded] = useState(false);
  const { elementRef: bodyRef, isClipped } = useIsClipped(!isExpanded, output.text);
  const download = useOutputDownload(output, printableRef);

  const content =
    output.format === "plain" ? (
      <p className={styles.plain}>{output.text}</p>
    ) : (
      <MarkdownContent markdown={output.markdown} />
    );

  if (!isResult) {
    return (
      <div className={joinClassNames(styles.message, tone === "error" && styles.error)}>
        {content}
      </div>
    );
  }

  return (
    <section className={styles.card} aria-label="Workflow output">
      <header className={styles.header}>
        <span className={styles.title}>
          <Icon name="file" size="lg" className={styles.titleIcon} />
          Output
        </span>
        <div className={styles.actions} role="group" aria-label="Output actions">
          <CopyButton text={output.text} />
          <DownloadMenu {...download.menu} />
        </div>
      </header>
      {download.errorMessage && (
        <p className={styles.exportError} role="alert">
          {download.errorMessage}
        </p>
      )}
      {/* Focusing something in the folded part (a link, a table) opens the rest. */}
      <div
        id={bodyId}
        ref={bodyRef}
        className={joinClassNames(styles.body, !isExpanded && styles.collapsed)}
        onFocusCapture={() => setIsExpanded(true)}
      >
        <div ref={printableRef}>{content}</div>
      </div>
      {isClipped && (
        <footer className={joinClassNames(styles.footer, !isExpanded && styles.fade)}>
          <Button
            size="sm"
            variant="secondary"
            leadingIcon="chevron-down"
            className={isExpanded ? styles.toggleExpanded : undefined}
            aria-expanded={isExpanded}
            aria-controls={bodyId}
            // The thread must not follow the card as it grows or shrinks (see useStickToLatest).
            data-keeps-scroll-position
            onClick={() => setIsExpanded((wasExpanded) => !wasExpanded)}
          >
            {isExpanded ? "Show less" : "Show more"}
          </Button>
        </footer>
      )}
    </section>
  );
}
