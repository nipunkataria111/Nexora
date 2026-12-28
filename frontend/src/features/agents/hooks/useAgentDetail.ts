import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import type { SerializedAppError } from "../../../errors";
import { ROUTE_PATHS } from "../../../router/routePaths";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import {
  loadLlmConfigurations,
  selectLlmConfigurationListStatus,
  selectLlmConfigurationSummaries,
} from "../../llmConfigurations";
import { toastShown } from "../../notifications";
import {
  changeAgentStatus,
  loadAgentDetail,
  removeAgent,
  selectAgentDetail,
  selectAgentDetailError,
  selectAgentDetailStatus,
} from "../store/agentsSlice";
import { useProjectReadyEffect, useProjectScope } from "../../projects";
import { fetchTools, type ToolSummary } from "../../tools";
import { useNamedAgentSkills } from "./useNamedAgentSkills";

export const AGENT_DETAIL_TABS = ["overview", "skill"] as const;
export type AgentDetailTabId = (typeof AGENT_DETAIL_TABS)[number];

/** The agent's mapped tools, named from the project's tools once they are read. */
export type AgentToolsState =
  { status: "loading" } | { status: "failed" } | { status: "ready"; tools: ToolSummary[] };

/**
 * Reads the project's tools to name the agent's mapped tools; nothing is requested when the agent
 * has none. A tool that is no longer in the project shows by its id.
 */
function useAgentTools(toolIds: readonly string[] | undefined): AgentToolsState {
  const { projectId } = useProjectScope();
  const [state, setState] = useState<AgentToolsState>({ status: "loading" });
  const toolKey = toolIds?.join("|") ?? "";
  useEffect(() => {
    if (!projectId || !toolKey) return;
    let isCurrent = true;
    setState({ status: "loading" });
    fetchTools(projectId).then(
      (projectTools) => {
        if (!isCurrent) return;
        const ids = toolKey.split("|");
        setState({
          status: "ready",
          tools: ids.map(
            (id) =>
              projectTools.find((tool) => tool.id === id) ?? {
                id,
                name: id,
                description: "",
                effect: "",
                integration: null,
                enabled: true,
                target: "Not found in this project",
                parametersSchema: {},
                requiresApproval: false,
                updateFields: {},
              },
          ),
        });
      },
      () => {
        if (isCurrent) setState({ status: "failed" });
      },
    );
    return () => {
      isCurrent = false;
    };
  }, [projectId, toolKey]);
  return toolKey ? state : { status: "ready", tools: [] };
}

function isAgentDetailTab(candidate: string | null): candidate is AgentDetailTabId {
  return AGENT_DETAIL_TABS.some((tabId) => tabId === candidate);
}

export function useAgentDetail(agentId: string) {
  const dispatch = useAppDispatch();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const storedDetail = useAppSelector((state) => selectAgentDetail(state, agentId));
  const nameSkills = useNamedAgentSkills(storedDetail ? [storedDetail.skills] : []);
  const detail = useMemo(
    () => (storedDetail ? { ...storedDetail, skills: nameSkills(storedDetail.skills) } : null),
    [nameSkills, storedDetail],
  );
  const detailStatus = useAppSelector((state) => selectAgentDetailStatus(state, agentId));
  const detailError = useAppSelector((state) => selectAgentDetailError(state, agentId));
  const llmConfigurations = useAppSelector(selectLlmConfigurationSummaries);
  const llmListStatus = useAppSelector(selectLlmConfigurationListStatus);
  const [isChangingStatus, setIsChangingStatus] = useState(false);
  const [isDeleteConfirmOpen, setIsDeleteConfirmOpen] = useState(false);
  const [isDeleting, setIsDeleting] = useState(false);
  const agentTools = useAgentTools(storedDetail?.toolIds);

  const requestedTab = searchParams.get("tab");
  const activeTabId: AgentDetailTabId = isAgentDetailTab(requestedTab) ? requestedTab : "overview";

  const reload = useCallback(() => {
    void dispatch(loadAgentDetail(agentId));
  }, [agentId, dispatch]);

  // Waits for the project list on a reload, and reloads when the project changes.
  useProjectReadyEffect(reload);

  useEffect(() => {
    if (llmListStatus === "idle") void dispatch(loadLlmConfigurations());
  }, [dispatch, llmListStatus]);

  const llmConfiguration =
    llmConfigurations.find((configuration) => configuration.id === detail?.llmConfigurationId) ??
    null;

  function changeTab(nextTabId: AgentDetailTabId) {
    setSearchParams(
      (currentParams) => {
        if (nextTabId === "overview") currentParams.delete("tab");
        else currentParams.set("tab", nextTabId);
        return currentParams;
      },
      { replace: true },
    );
  }

  async function togglePaused() {
    if (!detail) return;
    const nextStatus = detail.status === "paused" ? "active" : "paused";
    setIsChangingStatus(true);
    try {
      await dispatch(changeAgentStatus({ agentId, status: nextStatus })).unwrap();
      dispatch(
        toastShown(
          nextStatus === "paused" ? `${detail.name} paused.` : `${detail.name} resumed.`,
          "success",
        ),
      );
    } catch (rejection) {
      const statusError = rejection as SerializedAppError;
      if (statusError.code !== "UNAUTHORIZED") dispatch(toastShown(statusError.message, "error"));
    } finally {
      setIsChangingStatus(false);
    }
  }

  async function confirmDelete() {
    if (!detail) return;
    setIsDeleting(true);
    try {
      await dispatch(removeAgent(agentId)).unwrap();
      dispatch(toastShown(`${detail.name} was deleted.`, "success"));
      navigate(ROUTE_PATHS.agents, { replace: true });
    } catch (rejection) {
      const deleteError = rejection as SerializedAppError;
      if (deleteError.code !== "UNAUTHORIZED") dispatch(toastShown(deleteError.message, "error"));
      setIsDeleting(false);
    }
  }

  return {
    detail,
    isLoading: !detail && (detailStatus === "idle" || detailStatus === "loading"),
    errorMessage: detailError?.message ?? null,
    isNotFound: detailError?.code === "NOT_FOUND",
    reload,
    llmConfiguration,
    agentTools,
    activeTabId,
    changeTab,
    isChangingStatus,
    togglePaused: () => void togglePaused(),
    isDeleteConfirmOpen,
    openDeleteConfirm: () => setIsDeleteConfirmOpen(true),
    closeDeleteConfirm: () => setIsDeleteConfirmOpen(false),
    isDeleting,
    confirmDelete: () => void confirmDelete(),
  };
}
