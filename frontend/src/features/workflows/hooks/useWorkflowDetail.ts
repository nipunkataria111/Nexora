import { useCallback } from "react";
import { useSearchParams } from "react-router";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import {
  loadWorkflowDetail,
  selectWorkflowDetail,
  selectWorkflowDetailError,
  selectWorkflowDetailStatus,
} from "../store/workflowsSlice";
import { useProjectReadyEffect } from "../../projects";

export const WORKFLOW_DETAIL_TABS = ["builder", "details"] as const;
export type WorkflowDetailTabId = (typeof WORKFLOW_DETAIL_TABS)[number];

const DEFAULT_TAB: WorkflowDetailTabId = "builder";

function isWorkflowDetailTab(candidate: string | null): candidate is WorkflowDetailTabId {
  return WORKFLOW_DETAIL_TABS.some((tabId) => tabId === candidate);
}

/** Loads one workflow and keeps the active tab in `?tab=` so it survives reloads and links. */
export function useWorkflowDetail(workflowId: string) {
  const dispatch = useAppDispatch();
  const [searchParams, setSearchParams] = useSearchParams();
  const detail = useAppSelector((state) => selectWorkflowDetail(state, workflowId));
  const detailStatus = useAppSelector((state) => selectWorkflowDetailStatus(state, workflowId));
  const detailError = useAppSelector((state) => selectWorkflowDetailError(state, workflowId));

  const requestedTab = searchParams.get("tab");
  const activeTabId = isWorkflowDetailTab(requestedTab) ? requestedTab : DEFAULT_TAB;

  const reload = useCallback(() => {
    void dispatch(loadWorkflowDetail(workflowId));
  }, [dispatch, workflowId]);

  // Waits for the project list on a reload, and reloads when the project changes.
  useProjectReadyEffect(reload);

  function changeTab(nextTabId: WorkflowDetailTabId) {
    setSearchParams(
      (currentParams) => {
        if (nextTabId === DEFAULT_TAB) currentParams.delete("tab");
        else currentParams.set("tab", nextTabId);
        return currentParams;
      },
      { replace: true },
    );
  }

  return {
    detail,
    isLoading: !detail && (detailStatus === "idle" || detailStatus === "loading"),
    errorMessage: detailError?.message ?? null,
    isNotFound: detailError?.code === "NOT_FOUND",
    reload,
    activeTabId,
    changeTab,
  };
}
