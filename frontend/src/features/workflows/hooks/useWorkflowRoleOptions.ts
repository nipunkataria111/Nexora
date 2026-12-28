import { useEffect, useState } from "react";
import { useProjectScope } from "../../projects";
import { fetchWorkflowRoleOptions } from "../api/workflowsApi";
import type { WorkflowRoleOption } from "../types";

interface RoleOptionsResult {
  projectId: string;
  roles: WorkflowRoleOption[] | null;
}

/** Asked each time the field opens, so a role created a moment ago is there. */
export function useWorkflowRoleOptions() {
  const { projectId } = useProjectScope();
  const [result, setResult] = useState<RoleOptionsResult | null>(null);

  useEffect(() => {
    if (!projectId) return undefined;
    let isCurrent = true;
    fetchWorkflowRoleOptions(projectId)
      .then((roles) => isCurrent && setResult({ projectId, roles }))
      .catch(() => isCurrent && setResult({ projectId, roles: null }));
    return () => {
      isCurrent = false;
    };
  }, [projectId]);

  const current = result?.projectId === projectId ? result : null;
  return {
    roles: current?.roles ?? [],
    isLoading: current === null,
    hasFailed: current !== null && current.roles === null,
  };
}
