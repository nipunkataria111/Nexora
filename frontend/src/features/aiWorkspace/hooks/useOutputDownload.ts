import { useState, type RefObject } from "react";
import type { DownloadChoice } from "../../../components/DownloadMenu";
import { reportError, toAppError } from "../../../errors";
import { buildOutputFile, type OutputFormat, type PreparedOutput } from "../outputFormat";
import { saveBlobAsFile } from "../services/artifactDownload";
import { createOutputPdf, PDF_FILE_NAME } from "../services/outputPdf";

export const OUTPUT_FORMAT_LABELS: Readonly<Record<OutputFormat, string>> = {
  markdown: "Markdown",
  json: "JSON",
  plain: "Plain text",
};

const MENU_LABELS = { label: "Download", menuLabel: "Download as" };
const PDF_ERROR_MESSAGE = "Couldn't create the PDF. Try again, or download another format.";

/**
 * The ways a workflow's output can be saved: as a PDF of `printableRef` (the output as shown), or
 * as a file of the output's own format.
 */
export function useOutputDownload(
  output: PreparedOutput,
  printableRef: RefObject<HTMLElement | null>,
) {
  const [pdfState, setPdfState] = useState<"idle" | "preparing" | "failed">("idle");
  const sourceFile = buildOutputFile(output);

  function downloadSource() {
    saveBlobAsFile(
      new Blob([sourceFile.content], { type: `${sourceFile.mimeType};charset=utf-8` }),
      sourceFile.fileName,
    );
  }

  async function downloadPdf() {
    if (!printableRef.current) return;
    setPdfState("preparing");
    try {
      saveBlobAsFile(await createOutputPdf(printableRef.current), PDF_FILE_NAME);
      setPdfState("idle");
    } catch (thrownError) {
      reportError(toAppError(thrownError), { action: "workflowOutput/downloadPdf" });
      setPdfState("failed");
    }
  }

  const choices: DownloadChoice[] = [
    { id: "pdf", label: "PDF", fileType: ".pdf", onSelect: () => void downloadPdf() },
    {
      id: "source",
      label: OUTPUT_FORMAT_LABELS[output.format],
      fileType: sourceFile.fileName.slice(sourceFile.fileName.lastIndexOf(".")),
      onSelect: downloadSource,
    },
  ];

  return {
    /** Everything the `DownloadMenu` needs. */
    menu: { ...MENU_LABELS, choices, isBusy: pdfState === "preparing" },
    errorMessage: pdfState === "failed" ? PDF_ERROR_MESSAGE : null,
  };
}
