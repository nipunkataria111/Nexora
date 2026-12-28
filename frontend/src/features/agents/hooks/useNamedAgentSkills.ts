import { useCallback, useEffect, useMemo } from "react";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { loadSkills, selectSkillListStatus, selectSkillSummaries } from "../../skills";
import type { AgentSkillReference } from "../types";

/** A skill the backend named none for: an agent's own copy, or a response without `skillNames`. */
function isUnnamed(skill: AgentSkillReference): boolean {
  return !skill.name;
}

export type NameAgentSkills = (skills: readonly AgentSkillReference[]) => AgentSkillReference[];

/**
 * Names the agent skills the backend left unnamed from the Skill Library (by the library skill
 * they are, or were copied from), falling back to that skill's id. The library (`GET /skills`) is
 * loaded once, and only when some skill needs a name.
 */
export function useNamedAgentSkills(skillLists: readonly (readonly AgentSkillReference[])[]) {
  const dispatch = useAppDispatch();
  const librarySkills = useAppSelector(selectSkillSummaries);
  const libraryStatus = useAppSelector(selectSkillListStatus);
  const needsLibrary = skillLists.some((skills) => skills.some(isUnnamed));

  useEffect(() => {
    if (needsLibrary && libraryStatus === "idle") void dispatch(loadSkills());
  }, [dispatch, libraryStatus, needsLibrary]);

  const namesById = useMemo(
    () => new Map(librarySkills.map((skill) => [skill.id, skill.name])),
    [librarySkills],
  );

  return useCallback<NameAgentSkills>(
    (skills) =>
      skills.map((skill) =>
        isUnnamed(skill)
          ? {
              ...skill,
              name:
                namesById.get(skill.baseSkillId) ||
                namesById.get(skill.id) ||
                skill.baseSkillId ||
                skill.id,
            }
          : skill,
      ),
    [namesById],
  );
}
