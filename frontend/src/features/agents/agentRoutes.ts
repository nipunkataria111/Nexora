import { ROUTE_PATHS } from "../../router/routePaths";

/** Draft key used for the create flow; edits use the agent id. */
export const NEW_AGENT_DRAFT_KEY = "new";

export function buildAgentDetailPath(agentId: string, tabId?: string): string {
  const detailPath = `${ROUTE_PATHS.agents}/${encodeURIComponent(agentId)}`;
  return tabId ? `${detailPath}?tab=${tabId}` : detailPath;
}

export function buildAgentEditorPath(agentId: string | null): string {
  return agentId
    ? `${ROUTE_PATHS.agents}/${encodeURIComponent(agentId)}/edit`
    : `${ROUTE_PATHS.agents}/new`;
}

export function buildAgentSkillViewPath(agentId: string, skillId: string): string {
  return `${buildAgentDetailPath(agentId)}/skills/${encodeURIComponent(skillId)}`;
}

export function buildAgentSkillEditorPath(agentId: string | null): string {
  return `${buildAgentEditorPath(agentId)}/skill`;
}
