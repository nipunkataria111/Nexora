import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router";
import type { SerializedAppError } from "../../../errors";
import { useDebouncedValue } from "../../../hooks/useDebouncedValue";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import {
  changeWorkflowStatus,
  copyWorkflow,
  loadWorkflows,
  removeWorkflow,
  selectWorkflowListError,
  selectWorkflowListStatus,
  selectWorkflowSummaries,
} from "../store/workflowsSlice";
import type { WorkflowStatus, WorkflowSummary } from "../types";
import { ALL_STATUSES_FILTER_VALUE, WORKFLOW_STATUS_DISPLAY } from "../workflowLabels";
import { useProjectReadyEffect } from "../../projects";

const SEARCH_DEBOUNCE_MS = 250;
const PARAM_SEARCH = "q";
const PARAM_STATUS = "status";

export function getToggledStatus(status: WorkflowStatus): WorkflowStatus {
  return status === "active" ? "inactive" : "active";
}

/**
 * Loads workflows, owns the search/status filters (mirrored to the URL in one write per change)
 * and the row actions: duplicate, activate/deactivate and delete.
 */
export function useWorkflowsList() {
  const dispatch = useAppDispatch();
  const [searchParams, setSearchParams] = useSearchParams();
  const workflows = useAppSelector(selectWorkflowSummaries);
  const listStatus = useAppSelector(selectWorkflowListStatus);
  const listError = useAppSelector(selectWorkflowListError);

  const [searchText, setSearchText] = useState(() => searchParams.get(PARAM_SEARCH) ?? "");
  const [statusFilter, setStatusFilter] = useState(
    () => searchParams.get(PARAM_STATUS) ?? ALL_STATUSES_FILTER_VALUE,
  );
  const debouncedSearchText = useDebouncedValue(searchText, SEARCH_DEBOUNCE_MS);
  const [busyWorkflowId, setBusyWorkflowId] = useState<string | null>(null);
  const [pendingCopy, setPendingCopy] = useState<WorkflowSummary | null>(null);
  const [pendingDeletion, setPendingDeletion] = useState<WorkflowSummary | null>(null);
  const [isDeleting, setIsDeleting] = useState(false);

  const reloadList = useCallback(() => {
    void dispatch(loadWorkflows());
  }, [dispatch]);

  // Waits for the project list on a reload, and reloads when the project changes.
  useProjectReadyEffect(reloadList);

  useEffect(() => {
    const nextParams = new URLSearchParams();
    const trimmedSearch = debouncedSearchText.trim();
    if (trimmedSearch) nextParams.set(PARAM_SEARCH, trimmedSearch);
    if (statusFilter !== ALL_STATUSES_FILTER_VALUE) nextParams.set(PARAM_STATUS, statusFilter);
    if (nextParams.toString() !== searchParams.toString()) {
      setSearchParams(nextParams, { replace: true });
    }
  }, [debouncedSearchText, searchParams, setSearchParams, statusFilter]);

  const visibleWorkflows = useMemo(() => {
    const normalizedQuery = debouncedSearchText.trim().toLowerCase();
    return workflows.filter((workflow) => {
      const matchesQuery =
        !normalizedQuery ||
        workflow.name.toLowerCase().includes(normalizedQuery) ||
        workflow.description.toLowerCase().includes(normalizedQuery);
      const matchesStatus =
        statusFilter === ALL_STATUSES_FILTER_VALUE || workflow.status === statusFilter;
      return matchesQuery && matchesStatus;
    });
  }, [debouncedSearchText, statusFilter, workflows]);

  function reportFailure(rejection: unknown) {
    const actionError = rejection as SerializedAppError;
    if (actionError.code !== "UNAUTHORIZED") dispatch(toastShown(actionError.message, "error"));
  }

  /** The copy goes into the phase chosen for it, and is seen by the roles of that phase. */
  async function duplicate(workflow: WorkflowSummary, phaseId: string) {
    setBusyWorkflowId(workflow.id);
    try {
      const copiedWorkflow = await dispatch(copyWorkflow({ ...workflow, phaseId })).unwrap();
      const copyStatus = WORKFLOW_STATUS_DISPLAY[copiedWorkflow.status].label.toLowerCase();
      dispatch(toastShown(`${copiedWorkflow.name} created (${copyStatus}).`, "success"));
      setPendingCopy(null);
    } catch (rejection) {
      reportFailure(rejection);
    } finally {
      setBusyWorkflowId(null);
    }
  }

  async function toggleStatus(workflow: WorkflowSummary) {
    const nextStatus = getToggledStatus(workflow.status);
    setBusyWorkflowId(workflow.id);
    try {
      await dispatch(
        changeWorkflowStatus({ workflowId: workflow.id, status: nextStatus }),
      ).unwrap();
      dispatch(
        toastShown(
          nextStatus === "inactive"
            ? `${workflow.name} deactivated.`
            : `${workflow.name} activated.`,
          "success",
        ),
      );
    } catch (rejection) {
      reportFailure(rejection);
    } finally {
      setBusyWorkflowId(null);
    }
  }

  async function confirmDelete() {
    if (!pendingDeletion) return;
    setIsDeleting(true);
    try {
      await dispatch(removeWorkflow(pendingDeletion.id)).unwrap();
      dispatch(toastShown(`${pendingDeletion.name} was deleted.`, "success"));
      setPendingDeletion(null);
    } catch (rejection) {
      reportFailure(rejection);
    } finally {
      setIsDeleting(false);
    }
  }

  return {
    totalCount: workflows.length,
    visibleWorkflows,
    isLoading: listStatus === "loading" || listStatus === "idle",
    errorMessage: listError?.message ?? null,
    reloadList,
    searchText,
    setSearchText,
    statusFilter,
    setStatusFilter,
    existingNames: workflows.map((workflow) => workflow.name),
    busyWorkflowId,
    pendingCopy,
    requestCopy: setPendingCopy,
    cancelCopy: () => setPendingCopy(null),
    confirmCopy: (phaseId: string) => {
      if (pendingCopy) void duplicate(pendingCopy, phaseId);
    },
    isCopying: pendingCopy !== null && busyWorkflowId === pendingCopy.id,
    toggleStatus: (workflow: WorkflowSummary) => void toggleStatus(workflow),
    pendingDeletion,
    requestDelete: setPendingDeletion,
    cancelDelete: () => setPendingDeletion(null),
    isDeleting,
    confirmDelete: () => void confirmDelete(),
  };
}
