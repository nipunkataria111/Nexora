import { useCallback, useEffect, useRef, useState } from "react";
import { toAppError } from "../../../errors";
import { fetchAgents, type AgentSummary } from "../../agents";

/**
 * The agents of the project being viewed (which may differ from the active project the Agents
 * screen uses). Fetched only while `isNeeded`, e.g. when the Agent availability section is open.
 */
export function useProjectAgents(projectId: string, isNeeded = true) {
  const [agents, setAgents] = useState<AgentSummary[] | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  // Only the latest request may update state (the project can change while one is in flight).
  const latestRequestRef = useRef(0);

  const load = useCallback(async () => {
    const requestNumber = latestRequestRef.current + 1;
    latestRequestRef.current = requestNumber;
    setAgents(null);
    setErrorMessage(null);
    try {
      const projectAgents = await fetchAgents(projectId);
      if (latestRequestRef.current === requestNumber) setAgents(projectAgents);
    } catch (loadError) {
      if (latestRequestRef.current === requestNumber) {
        setErrorMessage(toAppError(loadError).message);
      }
    }
  }, [projectId]);

  useEffect(() => {
    if (!isNeeded) return;
    void load();
    return () => {
      // Invalidates the in-flight request on unmount or project change.
      latestRequestRef.current += 1;
    };
  }, [isNeeded, load]);

  return {
    agents: agents ?? [],
    isLoading: isNeeded && agents === null && errorMessage === null,
    errorMessage,
    reload: () => void load(),
  };
}
