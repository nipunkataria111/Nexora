import { useEffect } from "react";
import { AppError } from "../../errors";
import { useAppSelector } from "../../store/hooks";
import type { RootState } from "../../store/store";
import { selectActiveProjectId, selectProjectListStatus } from "./store/projectsSlice";

const NO_PROJECT_MESSAGE =
  "Select a project in the top bar first. If there are none, ask an admin for access.";

/**
 * Agents, skills and workflows live under `/projects/{projectId}/…` on the backend; these screens
 * use the project chosen in the top-bar switcher. Thunks call this to get it.
 */
export function requireActiveProjectId(state: RootState): string {
  const projectId = selectActiveProjectId(state);
  if (!projectId) throw new AppError("NO_PROJECT", NO_PROJECT_MESSAGE);
  return projectId;
}

/**
 * For hooks of project-scoped screens: `isResolving` is true until the project list has loaded,
 * so screens wait (instead of failing) on a cold start or reload.
 */
export function useProjectScope() {
  const projectId = useAppSelector(selectActiveProjectId);
  const listStatus = useAppSelector(selectProjectListStatus);
  return { projectId, isResolving: listStatus === "idle" || listStatus === "loading" };
}

/**
 * Runs `load` once the project list has resolved, and again whenever the active project changes.
 * Project-scoped screens use it instead of loading on mount, which would fail on a reload while
 * the projects are still loading.
 */
export function useProjectReadyEffect(load: () => void) {
  const { projectId, isResolving } = useProjectScope();
  useEffect(() => {
    if (!isResolving) load();
  }, [isResolving, load, projectId]);
}
