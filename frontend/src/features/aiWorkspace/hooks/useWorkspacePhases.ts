import { useEffect, useMemo, useState } from "react";
import type { WorkflowSummary } from "../../workflows";
import { useProjectPhases } from "../../projectConfiguration";

/**
 * The active project's phases in the top bar: which one is chosen and which workflows that leaves.
 * `refreshKey` changes when the run on screen moves on, so the plan is read again.
 */
export function useWorkspacePhases(
  projectId: string | null,
  refreshKey: string,
  workflows: readonly WorkflowSummary[],
) {
  const state = useProjectPhases(projectId);
  const [chosenId, setChosenId] = useState("");
  const phases = useMemo(() => state.plan?.phases ?? [], [state.plan]);
  const selected = phases.find((phase) => phase.id === chosenId) ?? null;
  const { reload } = state;

  useEffect(() => {
    reload();
  }, [refreshKey, reload]);

  const offered = useMemo(
    () =>
      selected
        ? workflows.filter((workflow) =>
            selected.workflows.some((item) => item.workflowId === workflow.id),
          )
        : workflows,
    [selected, workflows],
  );

  return { ...state, phases, selected, select: setChosenId, workflows: offered };
}

export type WorkspacePhases = ReturnType<typeof useWorkspacePhases>;
