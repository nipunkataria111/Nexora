export const NO_PROJECT_MESSAGE = "Select a project in the top bar before sending.";
export const NO_WORKFLOW_MESSAGE = "Choose a workflow before sending.";
/**
 * Documents go through the ingestion service before the workflow runs. Until
 * those are available (see `documents/documentServices.ts`) a message with documents is refused
 * rather than sent without them.
 */
export const DOCUMENTS_UNAVAILABLE_MESSAGE =
  "Attached documents can't be processed yet. Remove them to send your message.";

export interface SubmitContext {
  projectId: string | null;
  workflowId: string | null;
  /** Auto mode: the workflow is chosen after sending, so none is needed now. */
  isAutoRouted?: boolean;
  attachmentCount: number;
  /** Whether the document services can process attachments. */
  documentsAvailable: boolean;
}

/** Why the request cannot be sent, or null when it can. The first problem found is reported. */
export function getSubmitBlocker({
  projectId,
  workflowId,
  attachmentCount,
  documentsAvailable,
  isAutoRouted = false,
}: SubmitContext): string | null {
  if (!projectId) return NO_PROJECT_MESSAGE;
  if (!workflowId && !isAutoRouted) return NO_WORKFLOW_MESSAGE;
  if (attachmentCount > 0 && !documentsAvailable) return DOCUMENTS_UNAVAILABLE_MESSAGE;
  return null;
}
