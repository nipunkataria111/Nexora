import { useRef, useState } from "react";
import { reportError, toAppError } from "../../../errors";
import { useAppDispatch } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { downloadKnowledgeDocument, type DownloadFormat } from "../services/documentDownload";
import type { KnowledgeDocument } from "../types";

/** Downloads of documents: which are being prepared, and a message when one fails. */
export function useDocumentDownload() {
  const dispatch = useAppDispatch();
  const [downloadingIds, setDownloadingIds] = useState<ReadonlySet<string>>(new Set());
  const inFlight = useRef(new Set<string>());

  async function run(target: KnowledgeDocument, format: DownloadFormat) {
    if (inFlight.current.has(target.id)) return;
    inFlight.current.add(target.id);
    setDownloadingIds(new Set(inFlight.current));
    try {
      await downloadKnowledgeDocument(target.id, format);
    } catch (thrownError) {
      const appError = toAppError(thrownError);
      reportError(appError, { action: "downloadKnowledgeDocument" });
      dispatch(toastShown(`Could not download ${target.title}. ${appError.message}`, "error"));
    } finally {
      inFlight.current.delete(target.id);
      setDownloadingIds(new Set(inFlight.current));
    }
  }

  return {
    downloadingIds,
    download: (target: KnowledgeDocument, format: DownloadFormat) => void run(target, format),
  };
}
