import { useEffect, useState } from "react";
import { fetchPhaseRoleOptions } from "../api/projectPhasesApi";
import type { PhaseRole } from "../types";

interface RoleOptionsResult {
  projectId: string | null;
  roles: PhaseRole[] | null;
}

/**
 * The roles a phase can be given. Asked each time a form opens, so a role created a moment ago is
 * there. `projectId` null: the project is still being created.
 */
export function usePhaseRoleOptions(projectId: string | null) {
  const [result, setResult] = useState<RoleOptionsResult | null>(null);

  useEffect(() => {
    let isCurrent = true;
    fetchPhaseRoleOptions(projectId)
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
