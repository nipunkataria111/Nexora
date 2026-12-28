import { useState } from "react";
import type { WorkflowSummary } from "../../workflows";

/** The selector's value for Auto mode; workflow ids are never this. */
export const AUTO_SELECTION = "auto";

/**
 * What the next message runs: Auto, or one of the project's workflows. Auto unless the person
 * chose one, or a run opened from History brought its own. A choice that isn't in the project's
 * list (another project's, or a workflow since deactivated) falls back to Auto.
 */
export function useWorkflowSelection(
  workflows: readonly WorkflowSummary[],
  isLoading: boolean,
  openedWorkflowId: string | null,
) {
  const [chosen, setChosen] = useState<string | null>(null);
  const preferred = chosen ?? openedWorkflowId ?? AUTO_SELECTION;
  const isAuto =
    preferred === AUTO_SELECTION ||
    (!isLoading && !workflows.some((workflow) => workflow.id === preferred));

  return {
    value: isAuto ? AUTO_SELECTION : preferred,
    isAuto,
    // Nothing is chosen while the list reloads: it may still be the previous project's.
    workflowId: isAuto || isLoading ? null : preferred,
    select: setChosen,
  };
}
