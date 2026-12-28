import { useEffect, useState } from "react";
import { reportError, toAppError } from "../../../errors";
import { fetchWorkflows } from "../../workflows";
import type { WorkflowChoice } from "../components/PhaseWorkflows";

/** The project's workflows, as choices for a phase. An empty list if they can't be read. */
export function useWorkflowChoices(projectId: string): WorkflowChoice[] {
  const [choices, setChoices] = useState<WorkflowChoice[]>([]);

  useEffect(() => {
    let isCurrent = true;
    setChoices([]);
    fetchWorkflows(projectId).then(
      (workflows) => {
        if (isCurrent)
          setChoices(
            workflows.map(({ id, name, phase }) => ({ id, name, phaseId: phase?.id ?? null })),
          );
      },
      (loadError: unknown) =>
        reportError(toAppError(loadError), { action: "projectConfiguration/loadWorkflowChoices" }),
    );
    return () => {
      isCurrent = false;
    };
  }, [projectId]);

  return choices;
}
