import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { MarkdownContent } from "../../aiWorkspace/components/MarkdownContent/MarkdownContent";
import { saveBlobAsFile } from "../../aiWorkspace/services/artifactDownload";
import { createOutputPdf } from "../../aiWorkspace/services/outputPdf";
import { fetchKnowledgeDocument } from "../api/knowledgeApi";
import type { KnowledgeDocument } from "../types";
import styles from "./documentDownload.module.scss";

export type DownloadFormat = "pdf" | "markdown";

const MAX_STEM_CHARS = 100;
// Names Windows keeps for devices, with or without an extension.
const RESERVED_NAME = /^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$/i;

/** The title as a file name: letters of any language are kept; what a file system refuses is not. */
export function toDocumentFileName(title: string, extension: "pdf" | "md"): string {
  const cleaned = title.replace(/[<>:"/\\|?*\p{Cc}\p{Cf}]/gu, " ").replace(/\s+/g, " ");
  // By code point, so a cut never splits a character in two.
  const stem = Array.from(cleaned)
    .slice(0, MAX_STEM_CHARS)
    .join("")
    .replace(/^[\s.]+|[\s.]+$/g, "");
  const safe = !stem ? "document" : RESERVED_NAME.test(stem) ? `_${stem}` : stem;
  return `${safe}.${extension}`;
}

/** Draws the whole stored document, off screen, the way it should read on paper. */
async function createDocumentPdf(document_: KnowledgeDocument, content: string): Promise<Blob> {
  const container = document.createElement("div");
  const root = createRoot(container);
  try {
    flushSync(() =>
      root.render(
        document_.documentType === "markdown" ? (
          <MarkdownContent markdown={content} />
        ) : (
          <pre className={styles.plain}>{content}</pre>
        ),
      ),
    );
    return await createOutputPdf(container);
  } finally {
    root.unmount();
  }
}

/**
 * Saves a knowledge document as a file. The content is read from the backend each time (which
 * checks that the person may read it), never taken from the card's preview.
 */
export async function downloadKnowledgeDocument(
  documentId: string,
  format: DownloadFormat,
): Promise<void> {
  const stored = await fetchKnowledgeDocument(documentId);
  if (stored.content === null) throw new Error("The document has no content.");
  if (format === "markdown") {
    const file = new Blob([stored.content], { type: "text/markdown;charset=utf-8" });
    saveBlobAsFile(file, toDocumentFileName(stored.title, "md"));
    return;
  }
  const file = await createDocumentPdf(stored, stored.content);
  saveBlobAsFile(file, toDocumentFileName(stored.title, "pdf"));
}
