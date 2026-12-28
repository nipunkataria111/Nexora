import { useState } from "react";
import { useNavigate } from "react-router";
import type { SerializedAppError } from "../../../errors";
import { ROUTE_PATHS } from "../../../router/routePaths";
import { useAppDispatch } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { projectRemoved } from "../../projects";
import { removeProject } from "../store/projectConfigurationSlice";

/** Deletes a project, then returns to the list. A refusal is shown and nothing changes. */
export function useDeleteProject(projectId: string) {
  const dispatch = useAppDispatch();
  const navigate = useNavigate();
  const [isDeleting, setIsDeleting] = useState(false);

  async function deleteProject(projectName: string) {
    setIsDeleting(true);
    try {
      await dispatch(removeProject(projectId)).unwrap();
      void navigate(ROUTE_PATHS.projectConfiguration);
      dispatch(projectRemoved(projectId));
      dispatch(toastShown(`${projectName} was deleted.`, "success"));
    } catch (rejection) {
      const deleteError = rejection as SerializedAppError;
      if (deleteError.code !== "UNAUTHORIZED") dispatch(toastShown(deleteError.message, "error"));
    } finally {
      setIsDeleting(false);
    }
  }

  return { isDeleting, deleteProject };
}
