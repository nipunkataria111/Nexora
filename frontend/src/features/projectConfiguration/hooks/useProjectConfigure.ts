import { useCallback, useEffect, useState } from "react";
import { useLocation, useSearchParams } from "react-router";
import type { SerializedAppError } from "../../../errors";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { projectSaved } from "../../projects";
import {
  CONFIGURE_PAGE_SECTIONS,
  isConfigurePageSection,
  type ConfigureLocationState,
  type ConfigureSectionId,
} from "../projectRoutes";
import {
  loadProjectDetail,
  saveProjectUpdate,
  selectProjectDetail,
  selectProjectDetailError,
  selectProjectDetailStatus,
} from "../store/projectConfigurationSlice";
import type { ProjectUpdate } from "../types";
import { useProjectAgents } from "./useProjectAgents";
import { useProjectReferenceData } from "./useProjectReferenceData";

export function useProjectConfigure(projectId: string) {
  const dispatch = useAppDispatch();
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const referenceData = useProjectReferenceData();
  const detail = useAppSelector((state) => selectProjectDetail(state, projectId));
  const detailStatus = useAppSelector((state) => selectProjectDetailStatus(state, projectId));
  const detailError = useAppSelector((state) => selectProjectDetailError(state, projectId));

  const locationState = (location.state as ConfigureLocationState | null) ?? {};
  const [isCreatedBannerVisible, setIsCreatedBannerVisible] = useState(
    Boolean(locationState.isNewlyCreated),
  );
  const [editingSectionId, setEditingSectionId] = useState<ConfigureSectionId | null>(
    locationState.shouldStartEditing ? "details" : null,
  );
  const [isSaving, setIsSaving] = useState(false);

  const requestedSection = searchParams.get("section");
  const activeSectionId: ConfigureSectionId = isConfigurePageSection(requestedSection)
    ? requestedSection
    : "details";
  const activeSection =
    CONFIGURE_PAGE_SECTIONS.find((section) => section.id === activeSectionId) ??
    CONFIGURE_PAGE_SECTIONS[0];
  // Agents are only needed for the Agent availability section.
  const projectAgents = useProjectAgents(projectId, activeSection.id === "agents");

  const reload = useCallback(() => {
    void dispatch(loadProjectDetail(projectId));
  }, [dispatch, projectId]);

  useEffect(() => {
    reload();
  }, [reload]);

  function changeSection(nextSectionId: ConfigureSectionId) {
    setEditingSectionId(null);
    setSearchParams(
      (currentParams) => {
        if (nextSectionId === "details") currentParams.delete("section");
        else currentParams.set("section", nextSectionId);
        return currentParams;
      },
      { replace: true },
    );
  }

  /** Saves one section; resolves true on success so the section can leave edit mode. */
  async function saveSection(update: ProjectUpdate): Promise<boolean> {
    setIsSaving(true);
    try {
      const savedProject = await dispatch(saveProjectUpdate({ projectId, update })).unwrap();
      dispatch(toastShown(`${activeSection.label} saved.`, "success"));
      // The top-bar project switcher shows project names.
      if (update.section === "details") {
        dispatch(projectSaved({ id: savedProject.id, name: savedProject.name }));
      }
      setEditingSectionId(null);
      return true;
    } catch (rejection) {
      const saveError = rejection as SerializedAppError;
      if (saveError.code !== "UNAUTHORIZED") dispatch(toastShown(saveError.message, "error"));
      return false;
    } finally {
      setIsSaving(false);
    }
  }

  return {
    ...referenceData,
    agents: projectAgents.agents,
    detail,
    isLoading: !detail && (detailStatus === "idle" || detailStatus === "loading"),
    errorMessage: detailError?.message ?? null,
    isNotFound: detailError?.code === "NOT_FOUND",
    reload,
    activeSection,
    changeSection,
    isEditing: editingSectionId === activeSectionId,
    startEditing: () => setEditingSectionId(activeSectionId),
    cancelEditing: () => setEditingSectionId(null),
    isSaving,
    saveSection,
    isCreatedBannerVisible,
    dismissCreatedBanner: () => setIsCreatedBannerVisible(false),
  };
}
