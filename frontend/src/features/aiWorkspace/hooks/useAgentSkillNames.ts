import { useEffect, useState } from "react";
import { loadAgentDetail, loadAgentSkills } from "../../agents/store/agentsSlice";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import type { RootState } from "../../../store/store";

interface SkillNames {
  names: string[];
  /** True when a skill is known only by its id (the agent response named none). */
  hasUnnamed: boolean;
}

/** The skills configured on one agent, from whatever the agents store already holds. */
function selectSkillNames(state: RootState, agentId: string): SkillNames | null {
  const agent =
    state.agents.detailsById[agentId] ??
    state.agents.summaries.find((summary) => summary.id === agentId);
  if (!agent) return null;
  return {
    // An agent's own copy comes unnamed; its original's id stands in until it is named.
    names: agent.skills.map((skill) => skill.name || skill.baseSkillId || skill.id),
    hasUnnamed: agent.skills.some((skill) => !skill.name || skill.name === skill.id),
  };
}

/**
 * Names read from `GET /agents/{id}/skills` (the skills as the agent uses them, its own copies
 * included), once per agent for the session.
 */
const agentSkillNames = new Map<string, Promise<string[]>>();

/**
 * The skill names of each listed agent, keyed by agent id. An agent the store doesn't know yet is
 * loaded once (`loadAgentDetail` skips agents it received recently); an agent whose skills are
 * known only by id has its skills read once to name them.
 */
export function useAgentSkillNames(agentIds: readonly string[]): Record<string, string[]> {
  const dispatch = useAppDispatch();
  const idsKey = agentIds.join("|");
  const skillsById = useAppSelector(
    (state) =>
      Object.fromEntries(
        agentIds.map((agentId) => [agentId, selectSkillNames(state, agentId)]),
      ) as Record<string, SkillNames | null>,
    (previous, next) => JSON.stringify(previous) === JSON.stringify(next),
  );
  const [namedById, setNamedById] = useState<Record<string, string[]>>({});
  const unnamedKey = Object.entries(skillsById)
    .filter(([, skills]) => skills?.hasUnnamed)
    .map(([agentId]) => agentId)
    .join("|");

  useEffect(() => {
    idsKey
      .split("|")
      .filter((agentId) => agentId && skillsById[agentId] === null)
      .forEach((agentId) => void dispatch(loadAgentDetail(agentId)));
    // Only a new agent appearing should trigger a load, not every change of the skills.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dispatch, idsKey]);

  useEffect(() => {
    let current = true;
    for (const agentId of unnamedKey.split("|").filter(Boolean)) {
      let request = agentSkillNames.get(agentId);
      if (!request) {
        request = dispatch(loadAgentSkills(agentId))
          .unwrap()
          .then((skills) => skills.map((skill) => skill.name).filter(Boolean))
          .catch(() => {
            // The ids stay on show; a later panel may try again.
            agentSkillNames.delete(agentId);
            return [];
          });
        agentSkillNames.set(agentId, request);
      }
      void request.then((names) => {
        if (current && names.length > 0) {
          setNamedById((previous) => ({ ...previous, [agentId]: names }));
        }
      });
    }
    return () => {
      current = false;
    };
  }, [dispatch, unnamedKey]);

  return Object.fromEntries(
    Object.entries(skillsById).map(([agentId, skills]) => [
      agentId,
      namedById[agentId] ?? skills?.names ?? [],
    ]),
  );
}
