import { useCallback, useEffect, useState } from "react";
import type { SerializedAppError } from "../../../errors";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { selectActiveProject, switchActiveProject } from "../../projects";
import {
  loadProjectDetail,
  saveProjectUpdate,
  selectProjectDetail,
  selectProjectDetailError,
  selectProjectDetailStatus,
} from "../store/projectConfigurationSlice";

/** Project overview: project facts plus Set as active project and Archive. */
export function useProjectOverview(projectId: string) {
  const dispatch = useAppDispatch();
  const detail = useAppSelector((state) => selectProjectDetail(state, projectId));
  const detailStatus = useAppSelector((state) => selectProjectDetailStatus(state, projectId));
  const detailError = useAppSelector((state) => selectProjectDetailError(state, projectId));
  const activeProject = useAppSelector(selectActiveProject);
  const [isArchiveConfirmOpen, setIsArchiveConfirmOpen] = useState(false);
  const [isArchiving, setIsArchiving] = useState(false);

  const reload = useCallback(() => {
    void dispatch(loadProjectDetail(projectId));
  }, [dispatch, projectId]);

  useEffect(() => {
    reload();
  }, [reload]);

  function setAsActiveProject() {
    if (!detail) return;
    dispatch(switchActiveProject(detail.id));
    dispatch(toastShown(`${detail.name} is now the active project.`, "success"));
  }

  async function confirmArchive() {
    if (!detail) return;
    setIsArchiving(true);
    try {
      await dispatch(
        saveProjectUpdate({ projectId, update: { section: "status", status: "archived" } }),
      ).unwrap();
      dispatch(toastShown(`${detail.name} was archived.`, "success"));
      setIsArchiveConfirmOpen(false);
    } catch (rejection) {
      const archiveError = rejection as SerializedAppError;
      if (archiveError.code !== "UNAUTHORIZED") dispatch(toastShown(archiveError.message, "error"));
    } finally {
      setIsArchiving(false);
    }
  }

  return {
    detail,
    isLoading: !detail && (detailStatus === "idle" || detailStatus === "loading"),
    errorMessage: detailError?.message ?? null,
    isNotFound: detailError?.code === "NOT_FOUND",
    reload,
    isActiveProject: activeProject?.id === projectId,
    setAsActiveProject,
    isArchiveConfirmOpen,
    openArchiveConfirm: () => setIsArchiveConfirmOpen(true),
    closeArchiveConfirm: () => setIsArchiveConfirmOpen(false),
    isArchiving,
    confirmArchive: () => void confirmArchive(),
  };
}
