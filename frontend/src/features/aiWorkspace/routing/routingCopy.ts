/** Wording of the workflow selector and of Auto mode. */

export const WORKFLOW_SELECTOR_LABEL = "Workflow";
export const WORKFLOW_SELECTOR_PLACEHOLDER = "Choose a workflow";
export const AUTO_LABEL = "Auto";
export const AUTO_DESCRIPTION = "Picks the workflow that fits your request";
export const ROUTING_MESSAGE = "Choosing the best workflow…";

export const NO_RUNNABLE_WORKFLOW_MESSAGE =
  "This project has no workflow that can run yet. Activate one in Workflows, then try again.";
export const ROUTING_FAILED_MESSAGE =
  "Auto mode couldn't choose a workflow. Try again, or choose one in the message box.";

function sentence(text: string): string {
  const trimmed = text.trim();
  if (!trimmed) return "";
  return /[.!?…]$/.test(trimmed) ? ` ${trimmed}` : ` ${trimmed}.`;
}

export function describeAutoSelection(workflowName: string, reason: string): string {
  return `Auto selected “${workflowName}”.${sentence(reason)}`;
}

export function describeNoMatchingWorkflow(reason: string): string {
  return `None of this project's workflows fits that request.${sentence(reason)} Rephrase it, or choose a workflow in the message box and press Try again.`;
}
