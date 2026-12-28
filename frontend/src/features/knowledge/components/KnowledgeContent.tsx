import { OutputMarkdown } from "../../aiWorkspace/components/OutputMarkdown/OutputMarkdown";
import type { KnowledgeDocument } from "../types";
import styles from "./KnowledgeDocumentDrawer.module.scss";

/** The complete document: Markdown is formatted, anything else is shown as written. */
export function KnowledgeContent({ document }: { document: KnowledgeDocument }) {
  const content = document.content ?? "";
  if (document.documentType === "markdown") {
    return (
      <div className={styles.content}>
        <OutputMarkdown content={content} />
      </div>
    );
  }
  return <pre className={styles.plain}>{content}</pre>;
}
