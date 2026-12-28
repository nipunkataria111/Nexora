import { useEffect, useMemo } from "react";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import {
  loadProjectRowExtras,
  selectProjectRowExtrasById,
} from "../store/projectConfigurationSlice";
import type { ProjectSummary } from "../types";

/**
 * The list's Workflow and Functional roles columns need each project's members and workflows,
 * which `GET /projects` doesn't include. They're fetched for the visible page only, and kept in
 * the store so returning to the list doesn't fetch them again (see `loadProjectRowExtras`).
 * TODO(backend): include workflow names and role counts in the list response to avoid this.
 */
export function useProjectRowExtras(visibleProjects: readonly ProjectSummary[]) {
  const dispatch = useAppDispatch();
  const extrasById = useAppSelector(selectProjectRowExtrasById);

  useEffect(() => {
    visibleProjects.forEach((project) => void dispatch(loadProjectRowExtras(project)));
  }, [dispatch, visibleProjects]);

  return useMemo(
    () =>
      visibleProjects.map((project) => {
        const extras = extrasById[project.id]?.extras;
        return extras ? { ...project, ...extras } : project;
      }),
    [extrasById, visibleProjects],
  );
}
