import type { AgentSkillReference } from "./types";

/**
 * How the agent form refers to an agent's skill. The form picks Skill Library skills, so a copy is
 * shown as its original; when the backend doesn't say which original, the copy's own id stands in.
 */
export function toFormSkillId(skill: AgentSkillReference): string {
  return skill.baseSkillId || skill.id;
}

/** The Skill select's value for the agent's own copy of a library skill (beside the library's). */
const AGENT_COPY_OPTION_PREFIX = "agent-copy:";

export function toAgentCopyOptionValue(skillId: string): string {
  return `${AGENT_COPY_OPTION_PREFIX}${skillId}`;
}

/** The library skill id an agent-copy option stands for; null for a plain library option. */
export function readAgentCopyOptionValue(optionValue: string): string | null {
  return optionValue.startsWith(AGENT_COPY_OPTION_PREFIX)
    ? optionValue.slice(AGENT_COPY_OPTION_PREFIX.length)
    : null;
}

/** The agent's own copy that the form's chosen skill stands for, if it has one. */
export function findAgentSkillCopy(
  skills: readonly AgentSkillReference[],
  formSkillId: string,
): AgentSkillReference | null {
  if (!formSkillId) return null;
  return (
    skills.find(
      (skill) =>
        skill.isAgentSpecificCopy &&
        (skill.id === formSkillId || skill.baseSkillId === formSkillId),
    ) ?? null
  );
}

/**
 * True when the id is one of the agent's copies, which the Skill Library doesn't have:
 * `GET /skills/{id}` must not be called with it (only `…/agents/{agentId}/skills/{id}`).
 */
export function isAgentSkillCopyId(
  skills: readonly AgentSkillReference[],
  skillId: string,
): boolean {
  return skills.some((skill) => skill.isAgentSpecificCopy && skill.id === skillId);
}
