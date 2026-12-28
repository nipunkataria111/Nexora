import { useCallback, useEffect, useMemo, useRef } from "react";
import { useSearchParams } from "react-router";
import { useProjectScope } from "../../projects";
import { fetchTools } from "../../tools";
import { fetchWorkflows, type WorkflowSummary } from "../../workflows";
import { fetchProjectUserNames, fetchRunJournal, type UserNames } from "../api/historyApi";
import { isActiveRunStatus } from "../historyLabels";
import { buildRunJournal } from "../journal/buildJournal";
import type { JournalEvent, RunJournalModel } from "../types";
import { useAsyncResource, type ResourceLoader } from "./useAsyncResource";
import { useResumeInWorkspace } from "./useResumeInWorkspace";
import { useRunPages } from "./useRunPages";

const PARAM_WORKFLOW = "workflow";
const PARAM_RUN = "run";

/** How often an unfinished run's journal is re-read. */
export const ACTIVE_RUN_POLL_MS = 5000;

/**
 * How many pages a link to a run (`?run=`) may read to find it: 5 pages are the latest 50 runs,
 * as many as History listed before runs were paged. A run older than that is not looked for.
 */
export const MAX_PAGES_TO_FIND_LINKED_RUN = 5;

const NO_WORKFLOWS: readonly WorkflowSummary[] = [];
const NO_USER_NAMES: UserNames = {};

/** Tool calls whose journal events carry only the tool's id, not its name. */
function hasUnnamedToolCalls(model: RunJournalModel | null): boolean {
  return Boolean(
    model?.steps.some((step) => step.toolCalls.some((call) => !call.name && call.toolId)),
  );
}

/** Names the tool calls the journal left unnamed, from the project's tools. */
function nameToolCalls(model: RunJournalModel, toolNames: ReadonlyMap<string, string>) {
  return {
    ...model,
    steps: model.steps.map((step) => ({
      ...step,
      toolCalls: step.toolCalls.map((call) => ({
        ...call,
        name: call.name || toolNames.get(call.toolId) || "",
      })),
    })),
  };
}

/**
 * Project → Workflow → Run → Journal. The project is the one chosen in the top bar; the workflow
 * and run live in the URL (`?workflow=&run=`), so a reload or a shared link reopens the same
 * journal. A selection that does not exist in the current project (another project was chosen,
 * or the link is old) is dropped instead of being requested.
 */
export function useHistory() {
  const { projectId, isResolving } = useProjectScope();
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedWorkflowId = searchParams.get(PARAM_WORKFLOW) ?? "";
  const requestedRunId = searchParams.get(PARAM_RUN) ?? "";

  const workflowsLoader = useMemo<ResourceLoader<WorkflowSummary[]> | null>(
    () => (projectId && !isResolving ? () => fetchWorkflows(projectId) : null),
    [isResolving, projectId],
  );
  const workflows = useAsyncResource(workflowsLoader);
  const workflowItems = workflows.data ?? NO_WORKFLOWS;
  const selectedWorkflow =
    workflowItems.find((workflow) => workflow.id === requestedWorkflowId) ?? null;
  const selectedWorkflowId = selectedWorkflow?.id ?? null;

  // Names are a nicety: any source that can't be read is skipped and runs show the user id.
  const userNamesLoader = useMemo<ResourceLoader<UserNames> | null>(
    () => (projectId && !isResolving ? (signal) => fetchProjectUserNames(projectId, signal) : null),
    [isResolving, projectId],
  );
  const userNames = useAsyncResource(userNamesLoader).data ?? NO_USER_NAMES;

  const runs = useRunPages(projectId, selectedWorkflowId);
  const runItems = runs.items;
  const selectedRun = runItems.find((run) => run.id === requestedRunId) ?? null;
  const selectedRunId = selectedRun?.id ?? null;
  const isRunActive = selectedRun ? isActiveRunStatus(selectedRun.status) : false;

  // Keyed by the run's id: its status changing (running → completed) must not refetch by itself.
  const journalLoader = useMemo<ResourceLoader<JournalEvent[]> | null>(
    () =>
      projectId && selectedRunId
        ? (signal) => fetchRunJournal(projectId, selectedRunId, signal)
        : null,
    [projectId, selectedRunId],
  );
  const journal = useAsyncResource(journalLoader);
  const builtJournal = useMemo(
    () => (journal.data ? buildRunJournal(journal.data, { isRunActive }) : null),
    [isRunActive, journal.data],
  );
  // The project's tools are read only when a tool call can't be named from the journal itself,
  // not on every poll; if they can't be read, the call shows as "Unknown tool".
  const needsToolNames = hasUnnamedToolCalls(builtJournal);
  const toolsLoader = useMemo<ResourceLoader<ReadonlyMap<string, string>> | null>(
    () =>
      projectId && needsToolNames
        ? async () => new Map((await fetchTools(projectId)).map((tool) => [tool.id, tool.name]))
        : null,
    [needsToolNames, projectId],
  );
  const toolNames = useAsyncResource(toolsLoader).data;
  const journalModel = useMemo(
    () => (builtJournal && toolNames ? nameToolCalls(builtJournal, toolNames) : builtJournal),
    [builtJournal, toolNames],
  );

  // Drop a selection the current project cannot show (switched project, stale or edited link).
  const hasWorkflowList = workflows.status === "succeeded";
  const hasRunList = runs.status === "succeeded";
  // A linked run that isn't among the runs read so far may be on an older page: those are read
  // (a few at most) before the link is given up.
  const isLookingForLinkedRun =
    Boolean(requestedRunId) &&
    hasRunList &&
    !selectedRunId &&
    runs.hasMore &&
    !runs.olderErrorMessage &&
    runs.pageCount < MAX_PAGES_TO_FIND_LINKED_RUN;
  const { loadOlder, isLoadingOlder } = runs;
  useEffect(() => {
    if (isLookingForLinkedRun && !isLoadingOlder) void loadOlder();
  }, [isLoadingOlder, isLookingForLinkedRun, loadOlder]);
  useEffect(() => {
    if (isLookingForLinkedRun) return;
    const nextParams = new URLSearchParams(searchParams);
    if (requestedWorkflowId && hasWorkflowList && !selectedWorkflowId) {
      nextParams.delete(PARAM_WORKFLOW);
      nextParams.delete(PARAM_RUN);
    } else if (requestedRunId && (!requestedWorkflowId || (hasRunList && !selectedRunId))) {
      nextParams.delete(PARAM_RUN);
    }
    if (nextParams.toString() !== searchParams.toString()) {
      setSearchParams(nextParams, { replace: true });
    }
  }, [
    hasRunList,
    hasWorkflowList,
    isLookingForLinkedRun,
    requestedRunId,
    requestedWorkflowId,
    searchParams,
    selectedRunId,
    selectedWorkflowId,
    setSearchParams,
  ]);

  // An unfinished run is followed until it ends; its last events are read once more at the end.
  const { refresh: refreshRuns } = runs;
  const { refresh: refreshJournal } = journal;
  useEffect(() => {
    if (!isRunActive) return;
    const timer = window.setInterval(() => {
      refreshRuns();
      refreshJournal();
    }, ACTIVE_RUN_POLL_MS);
    return () => window.clearInterval(timer);
  }, [isRunActive, refreshJournal, refreshRuns]);
  const lastSeenRun = useRef<{ id: string; isActive: boolean } | null>(null);
  useEffect(() => {
    const previous = lastSeenRun.current;
    lastSeenRun.current = selectedRunId ? { id: selectedRunId, isActive: isRunActive } : null;
    if (previous?.isActive && !isRunActive && previous.id === selectedRunId) refreshJournal();
  }, [isRunActive, refreshJournal, selectedRunId]);

  const selectWorkflow = useCallback(
    (workflowId: string) => setSearchParams({ [PARAM_WORKFLOW]: workflowId }),
    [setSearchParams],
  );
  const selectRun = useCallback(
    (runId: string) => {
      if (!selectedWorkflowId) return;
      setSearchParams({ [PARAM_WORKFLOW]: selectedWorkflowId, [PARAM_RUN]: runId });
    },
    [selectedWorkflowId, setSearchParams],
  );

  const clearRun = useCallback(() => {
    if (!selectedWorkflowId) return;
    setSearchParams({ [PARAM_WORKFLOW]: selectedWorkflowId });
  }, [selectedWorkflowId, setSearchParams]);

  const resumeInWorkspace = useResumeInWorkspace({
    projectId,
    workflow: selectedWorkflow,
    openRunDetails: selectRun,
    refreshRuns,
  });

  return {
    hasProject: Boolean(projectId),
    isProjectResolving: isResolving,
    workflows: {
      items: workflowItems,
      isLoading: workflows.status === "loading" || workflows.status === "idle",
      errorMessage: workflows.errorMessage,
      reload: workflows.reload,
    },
    selectedWorkflow,
    selectWorkflow,
    userNames,
    runs: {
      items: runItems,
      isLoading: runs.status === "loading" || isLookingForLinkedRun,
      errorMessage: runs.errorMessage,
      reload: runs.reload,
      hasMore: runs.hasMore,
      isLoadingOlder: runs.isLoadingOlder,
      olderErrorMessage: runs.olderErrorMessage,
      loadOlder: runs.loadOlder,
      resumingRunIds: resumeInWorkspace.resumingRunIds,
      resumeFailureMessage: resumeInWorkspace.resumeFailureMessage,
      resume: resumeInWorkspace.resume,
    },
    selectedRun,
    selectRun,
    clearRun,
    journal: {
      model: journalModel,
      isLoading: journal.status === "loading",
      errorMessage: journal.errorMessage,
      reload: journal.reload,
    },
  };
}
