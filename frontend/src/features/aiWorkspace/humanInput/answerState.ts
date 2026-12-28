import type { DocumentProgress } from "../documents/documentPipeline";
import type { AnswerInProgress } from "../store/aiWorkspaceSlice";

/** How an answer on its way shows on a question's form. */
export interface AnswerState {
  /** An answer (to this question, or a reply from the message box) is being sent: nothing can change. */
  isLocked: boolean;
  /** The documents of this question's answer being prepared, shown instead of the attachments. */
  documentProgress: readonly DocumentProgress[];
}

/**
 * How an answer on its way affects the form that asks the questions `inputIds` (null: the oldest
 * open one).
 */
export function describeAnswerState(
  answer: AnswerInProgress | null,
  inputIds: readonly (string | null)[],
): AnswerState {
  if (!answer) return { isLocked: false, documentProgress: [] };
  const isThisForm = inputIds.some((inputId) => inputId === null || answer.inputId === inputId);
  return { isLocked: true, documentProgress: isThisForm ? answer.documentProgress : [] };
}
