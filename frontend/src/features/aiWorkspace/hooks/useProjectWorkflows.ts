import { useCallback, useMemo } from "react";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { useProjectReadyEffect } from "../../projects";
import {
  loadWorkflows,
  selectWorkflowListError,
  selectWorkflowListStatus,
  selectWorkflowSummaries,
} from "../../workflows";

const LOAD_FAILED_MESSAGE = "We couldn't load this project's workflows.";

/**
 * The active project's workflows that can be chosen from the chat box. They load once the project
 * list has resolved and reload whenever the project changes; disabled workflows are left out.
 */
export function useProjectWorkflows() {
  const dispatch = useAppDispatch();
  const summaries = useAppSelector(selectWorkflowSummaries);
  const listStatus = useAppSelector(selectWorkflowListStatus);
  const listError = useAppSelector(selectWorkflowListError);

  const reload = useCallback(() => {
    void dispatch(loadWorkflows());
  }, [dispatch]);

  useProjectReadyEffect(reload);

  const workflows = useMemo(
    () => summaries.filter((workflow) => workflow.status === "active"),
    [summaries],
  );

  return {
    workflows,
    /** Workflows left out because they're inactive (they can't run until activated). */
    inactiveCount: summaries.length - workflows.length,
    isLoading: listStatus === "idle" || listStatus === "loading",
    errorMessage: listStatus === "failed" ? (listError?.message ?? LOAD_FAILED_MESSAGE) : null,
    reload,
  };
}
