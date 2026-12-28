import type { DocumentPhase, DocumentProgress, DocumentStageState } from "./documentPipeline";

/** "extract_text" → "Extract text". */
export function toStageLabel(rawValue: string): string {
  const words = rawValue.replace(/[_-]+/g, " ").trim().toLowerCase();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : "";
}

/** The badge of a document's row. */
export const DOCUMENT_PHASE_LABELS: Record<DocumentPhase, string> = {
  uploading: "Uploading",
  queued: "Queued",
  processing: "Processing",
  ready: "Ready",
  failed: "Failed",
};

/** One step of a document's preparation, as the card's tracker shows it. */
export interface DocumentStep {
  label: string;
  state: DocumentStageState;
}

/**
 * Upload, then the service's own stages (or one "Processing" step until it names them), then
 * Ready, each done, at work, still to come or failed.
 */
export function listDocumentSteps({ phase, stages }: DocumentProgress): DocumentStep[] {
  const isUploaded = phase !== "uploading";
  const serviceSteps: DocumentStep[] =
    stages.length > 0
      ? stages.map((stage) => ({ label: toStageLabel(stage.name), state: stage.state }))
      : [
          {
            label: "Processing",
            state:
              phase === "ready"
                ? "done"
                : phase === "failed"
                  ? "failed"
                  : phase === "processing"
                    ? "active"
                    : "waiting",
          },
        ];
  return [
    { label: "Upload", state: isUploaded ? "done" : "active" },
    ...serviceSteps,
    { label: "Ready", state: phase === "ready" ? "done" : "waiting" },
  ];
}

/** How far along a document is, 0–100, by the steps it has finished. */
export function measureDocumentProgress(progress: DocumentProgress): number {
  const steps = listDocumentSteps(progress);
  const done = steps.filter((step) => step.state === "done").length;
  return Math.round((done / steps.length) * 100);
}

/** What the document is doing now, in words: the step at work, or where it stands. */
export function describeDocumentActivity(progress: DocumentProgress): string {
  switch (progress.phase) {
    case "uploading":
      return "Uploading to the knowledge base";
    case "queued":
      return "Waiting to be processed";
    case "ready":
      return "Ready for the agents to search";
    case "failed":
      return "Couldn't be processed";
    case "processing": {
      const activeStep = listDocumentSteps(progress).find((step) => step.state === "active");
      return activeStep ? `${activeStep.label}…` : "Processing…";
    }
  }
}
