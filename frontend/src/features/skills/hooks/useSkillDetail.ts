import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router";
import type { SerializedAppError } from "../../../errors";
import { ROUTE_PATHS } from "../../../router/routePaths";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { nextToggleStatus, SKILL_STATUS_DISPLAY } from "../skillLabels";
import { buildSkillDetailPath } from "../skillRoutes";
import {
  copySkill,
  loadSkillDetail,
  removeSkill,
  selectSkillDetail,
  selectSkillDetailError,
  selectSkillDetailStatus,
  setSkillStatus,
} from "../store/skillsSlice";

export function useSkillDetail(skillId: string) {
  const dispatch = useAppDispatch();
  const navigate = useNavigate();
  const detail = useAppSelector((state) => selectSkillDetail(state, skillId));
  const detailStatus = useAppSelector((state) => selectSkillDetailStatus(state, skillId));
  const detailError = useAppSelector((state) => selectSkillDetailError(state, skillId));
  const [isBusy, setIsBusy] = useState(false);
  const [isDeleteConfirmOpen, setIsDeleteConfirmOpen] = useState(false);

  const reload = useCallback(() => {
    void dispatch(loadSkillDetail(skillId));
  }, [dispatch, skillId]);

  // The Skill Library is global, so it doesn't wait for the active project.
  useEffect(() => {
    reload();
  }, [reload]);

  function reportFailure(rejection: unknown) {
    const actionError = rejection as SerializedAppError;
    if (actionError.code !== "UNAUTHORIZED") dispatch(toastShown(actionError.message, "error"));
  }

  async function duplicate() {
    setIsBusy(true);
    try {
      const copiedSkill = await dispatch(copySkill(skillId)).unwrap();
      dispatch(toastShown(`${copiedSkill.name} created as a draft.`, "success"));
      navigate(buildSkillDetailPath(copiedSkill.id));
    } catch (rejection) {
      reportFailure(rejection);
    } finally {
      setIsBusy(false);
    }
  }

  async function toggleStatus() {
    if (!detail) return;
    setIsBusy(true);
    try {
      const status = nextToggleStatus(detail.status);
      await dispatch(setSkillStatus({ skillId, status })).unwrap();
      const statusLabel = SKILL_STATUS_DISPLAY[status].label.toLowerCase();
      dispatch(toastShown(`${detail.name} is now ${statusLabel}.`, "success"));
    } catch (rejection) {
      reportFailure(rejection);
    } finally {
      setIsBusy(false);
    }
  }

  async function confirmDelete() {
    if (!detail) return;
    setIsBusy(true);
    try {
      await dispatch(removeSkill(skillId)).unwrap();
      dispatch(toastShown(`${detail.name} was deleted.`, "success"));
      navigate(ROUTE_PATHS.skillLibrary, { replace: true });
    } catch (rejection) {
      reportFailure(rejection);
      setIsDeleteConfirmOpen(false);
      setIsBusy(false);
    }
  }

  return {
    detail,
    isLoading: !detail && (detailStatus === "idle" || detailStatus === "loading"),
    errorMessage: detailError?.message ?? null,
    isNotFound: detailError?.code === "NOT_FOUND",
    reload,
    isBusy,
    duplicate: () => void duplicate(),
    toggleStatus: () => void toggleStatus(),
    isDeleteConfirmOpen,
    openDeleteConfirm: () => setIsDeleteConfirmOpen(true),
    closeDeleteConfirm: () => setIsDeleteConfirmOpen(false),
    confirmDelete: () => void confirmDelete(),
  };
}
