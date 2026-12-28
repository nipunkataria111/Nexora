import { useEffect } from "react";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import {
  loadProjectFormOptions,
  loadProjectSummaries,
  selectProjectFormOptions,
  selectProjectFormOptionsStatus,
  selectProjectListStatus,
  selectProjectSummaries,
} from "../store/projectConfigurationSlice";

/**
 * Lookup data the project forms need: domains/tenants/catalogues and the project list (for the
 * project picker and name uniqueness). Each is loaded once per session. A project's agents and
 * workflows come with the project detail and `useProjectAgents`, since they belong to it.
 */
export function useProjectReferenceData() {
  const dispatch = useAppDispatch();
  const formOptions = useAppSelector(selectProjectFormOptions);
  const formOptionsStatus = useAppSelector(selectProjectFormOptionsStatus);
  const projects = useAppSelector(selectProjectSummaries);
  const projectListStatus = useAppSelector(selectProjectListStatus);

  useEffect(() => {
    if (formOptionsStatus === "idle") void dispatch(loadProjectFormOptions());
  }, [dispatch, formOptionsStatus]);
  useEffect(() => {
    if (projectListStatus === "idle") void dispatch(loadProjectSummaries());
  }, [dispatch, projectListStatus]);

  return {
    formOptions,
    hasFormOptionsFailed: formOptionsStatus === "failed",
    projects,
  };
}
