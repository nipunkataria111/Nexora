import type { HumanResponse } from "../humanInput/humanResponses";

/** Fixed wording of the AI Workspace that is not business data. Anything specific to a run comes from the run. */

export const ASSISTANT_NAME = "NEXORA AI";

export const PAGE_TITLE = "AI Workspace";

export const COMPOSER_PLACEHOLDER = "Describe what you want to accomplish...";
export const REPLY_PLACEHOLDER = "Reply with the missing information...";
export const COMPOSER_LABEL = "Describe what you want to accomplish";

export const COMPOSER_HINT = "Enter sends, Shift + Enter adds a new line.";
export const NO_PROJECT_LABEL = "No project selected";

export const INPUT_FORM_LABEL = "Your response";
export const INPUT_OPTIONS_LABEL = "Choose an answer";
export const INPUT_DETAILS_LABEL = "Add details or write your own answer";

/** An answer as one line: the options picked, then what was written. */
export function describeAttachedDocuments(documents: readonly string[]): string {
  return documents.length > 0 ? `Attached: ${documents.join(", ")}` : "";
}

export function describeInputAnswer(
  selectedOptions: readonly string[],
  answer: string,
  documents: readonly string[] = [],
): string {
  return [selectedOptions.join("; "), answer.trim(), describeAttachedDocuments(documents)]
    .filter(Boolean)
    .join(" — ");
}

export const INPUT_ATTACH_LABEL = "Attach documents";
export const INPUT_UPLOADING_HINT = "Uploading your documents…";
export const EMPTY_CHOICE_WITH_DOCUMENTS_MESSAGE =
  "Choose an option, write your answer or attach a document before submitting.";
export const EMPTY_CHOICE_ONLY_MESSAGE = "Choose an option before submitting.";
export const EMPTY_ANSWER_WITH_DOCUMENTS_MESSAGE =
  "Write your answer or attach a document before submitting.";

export function describeMultipleChoice(maxSelections: number | null): string {
  return maxSelections ? `Choose up to ${maxSelections}` : "Choose one or more";
}
export const INPUT_NO_LONGER_OPEN_MESSAGE =
  "That question is no longer waiting for an answer, so it was closed. The run's latest state is shown.";
export const INPUT_FORM_SUBMIT = "Submit information";
export const INPUT_PREVIOUS_LABEL = "Previous";
export const INPUT_NEXT_LABEL = "Next";

export function describeQuestionPosition(position: number, total: number): string {
  return `Question ${position} of ${total}`;
}

/** Some of a set of answers were accepted before one couldn't be sent. */
export function describePartlySentAnswers(sent: number, total: number, reason: string): string {
  return `${sent} of ${total} answers were sent. ${reason}`;
}
export const INPUT_FORM_HINT = "Or reply in the message box below.";
export const WAITING_REQUEST_NOTE = "What it needs shows here as soon as the platform reports it.";
export const INPUT_FORBIDDEN_MESSAGE =
  "You don't have permission to answer agents in this project. Ask an admin for the run.input permission.";

export function describeWaitingForRequest(stepName: string): string {
  return `${stepName} is waiting for a person before it can continue.`;
}

export function describeResumingAfterInput(stepName: string): string {
  return `${stepName} is continuing with your answer...`;
}

export const APPROVAL_FLAG = "Needs Approval";
export const INPUT_FLAG = "Needs Input";
export const APPROVAL_ARGUMENTS_LABEL = "Proposed arguments";
export const APPROVAL_COMMENT_LABEL = "Comment";
export const APPROVAL_COMMENT_HINT = "Optional. Sent to the agent with your decision.";
export const APPROVE_LABEL = "Approve";
export const REJECT_LABEL = "Reject";
export const APPROVE_ALL_LABEL = "Approve all for this run";
export const APPROVE_ALL_HINT =
  "Approve all for this run also approves every other tool call of this run, now and later. Questions and destructive tools still wait for you.";
export const APPROVED_FOR_RUN_LABEL = "Approved for this run";
export const APPROVAL_FORBIDDEN_MESSAGE =
  "You don't have permission to approve tool calls in this project. Ask an admin for the run.approve permission.";

export const APPROVAL_STARTER_ONLY_MESSAGE =
  "Only the person who started this run can approve this call: it uses their own connected account. You can still reject it.";

export const INPUT_STARTER_ONLY_MESSAGE =
  "Only the person who started this run can answer: the run uses their own connected accounts.";

export function describeApprovalRequest(agentName: string, toolName: string): string {
  return `${agentName} wants to call ${toolName || "a tool"}. It won't run until you approve it; if you reject it, the agent is told and can respond or try something else.`;
}

export function describeApprovalDecision(approved: boolean, toolName: string, comment: string) {
  const decision = `${approved ? "Approved" : "Rejected"} ${toolName || "the tool call"}.`;
  return comment.trim() ? `${decision} ${comment.trim()}` : decision;
}

/** The decision to approve every tool call of the run, as one line. */
export function describeApproveAllDecision(toolName: string, comment: string) {
  const decision = `Approved ${toolName || "the tool call"} and all further tool calls for this run.`;
  return comment.trim() ? `${decision} ${comment.trim()}` : decision;
}

/** A decision or answer as one line of text, for where it can't be shown with its agent. */
export function describeHumanResponse(response: HumanResponse): string {
  return response.kind === "approval"
    ? response.approveAllForRun
      ? describeApproveAllDecision(response.toolName, response.comment)
      : describeApprovalDecision(response.approved, response.toolName, response.comment)
    : describeInputAnswer(response.selectedOptions, response.answer, response.documents);
}

export function describeResumingAfterApproval(stepName: string): string {
  return `${stepName} is continuing after your decision...`;
}

/** The line under the greeting on the landing; names the project when one is active. */
export function describeLandingInvitation(projectName: string | null): string {
  return projectName
    ? `What would you like to work on in ${projectName}?`
    : "What would you like to work on?";
}

export const WORKING_MESSAGE = "Running your workflow…";

export function pluralize(count: number, singular: string): string {
  return `${count} ${count === 1 ? singular : `${singular}s`}`;
}

/** "2 of 6 agents completed"; "steps" when some of the workflow's steps are not performed by agents. */
export function describeAgentProgress(
  completedCount: number,
  totalCount: number,
  noun: "agent" | "step",
): string {
  return `${completedCount} of ${pluralize(totalCount, noun)} completed`;
}

export function describeStartMessage(
  workflowName: string,
  documentNames: readonly string[],
): string {
  const subject = workflowName || "the workflow";
  const documents = documentNames.length > 0 ? ` on ${documentNames.join(", ")}` : "";
  return `Starting ${subject}${documents}. I will ask you here if anything is missing.`;
}

export function describeCompletionMessage(
  workflowName: string,
  stepCount: number,
  noun: "agent" | "step",
): string {
  return `${workflowName || "The workflow"} is complete. All ${pluralize(stepCount, noun)} finished.`;
}

/** Stands in the conversation for a resumed run whose journal doesn't record what it was asked. */
export function describeResumedRunRequest(workflowName: string): string {
  return `Resume the ${workflowName} run.`;
}

export const RUN_SUMMARY_PENDING = "Writing a summary of this run...";
export const RUN_SUMMARY_UNAVAILABLE =
  "A summary of this run isn't available. The run's results are not affected.";
