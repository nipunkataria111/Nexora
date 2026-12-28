import { useEffect, useMemo } from "react";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import {
  loadAgents,
  selectAgentListError,
  selectAgentListStatus,
  selectAgentSummaries,
} from "../../agents";

/**
 * The active project's agents, for an agent step's "Performed by" lookup. Loaded only when
 * `isNeeded` (edit mode), and once: the Agents list shares the same store entry.
 */
export function useStepAgentOptions(isNeeded: boolean) {
  const dispatch = useAppDispatch();
  const agents = useAppSelector(selectAgentSummaries);
  const status = useAppSelector(selectAgentListStatus);
  const error = useAppSelector(selectAgentListError);

  useEffect(() => {
    if (isNeeded && status === "idle") void dispatch(loadAgents());
  }, [dispatch, isNeeded, status]);

  const agentOptions = useMemo(
    () =>
      agents.map((agent) => ({
        value: agent.id,
        label: agent.name || agent.id,
        description: agent.modelName,
      })),
    [agents],
  );
  const agentNamesById = useMemo(
    () => new Map(agents.map((agent) => [agent.id, agent.name || agent.id])),
    [agents],
  );

  return {
    agentOptions,
    agentNamesById,
    isLoading: status === "loading",
    errorMessage: error?.message ?? null,
  };
}
