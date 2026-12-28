import { ROUTE_PATHS } from "../../router/routePaths";

export function buildSkillDetailPath(skillId: string): string {
  return `${ROUTE_PATHS.skillLibrary}/${encodeURIComponent(skillId)}`;
}

export function buildSkillEditorPath(skillId: string): string {
  return `${ROUTE_PATHS.skillLibrary}/${encodeURIComponent(skillId)}/edit`;
}
