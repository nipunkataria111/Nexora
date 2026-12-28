import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { reportError, toAppError } from "../../../errors";
import { fetchWorkflowRuns, mergeRunPages, type WorkflowRunsPage } from "../api/historyApi";
import type { WorkflowRun } from "../types";
import { useAsyncResource, type ResourceLoader } from "./useAsyncResource";

/** The pages after the first, read only when asked for ("Load older runs"). */
interface OlderPages {
  /** The first page's loader these pages go with; pages of another workflow are never shown. */
  owner: ResourceLoader<WorkflowRunsPage> | null;
  runs: WorkflowRun[];
  /** Pages read so far, the first included. */
  pageCount: number;
  hasMore: boolean;
  isLoading: boolean;
  errorMessage: string | null;
}

const NO_OLDER_PAGES: OlderPages = {
  owner: null,
  runs: [],
  pageCount: 1,
  hasMore: false,
  isLoading: false,
  errorMessage: null,
};

/**
 * A workflow's runs, a page at a time. The first page (the newest runs) is a resource like any
 * other: `refresh` re-reads only it, so polling a running run costs one request. Older pages are
 * read on `loadOlder` and kept until another workflow is chosen or the list is reloaded.
 */
export function useRunPages(projectId: string | null, workflowId: string | null) {
  const firstPageLoader = useMemo<ResourceLoader<WorkflowRunsPage> | null>(
    () =>
      projectId && workflowId
        ? (signal) => fetchWorkflowRuns(projectId, workflowId, { signal })
        : null,
    [projectId, workflowId],
  );
  const firstPage = useAsyncResource(firstPageLoader);
  const [olderPages, setOlderPages] = useState<OlderPages>(NO_OLDER_PAGES);
  const older = olderPages.owner === firstPageLoader ? olderPages : NO_OLDER_PAGES;
  const olderRequest = useRef<AbortController | null>(null);

  // A request for another workflow's older runs is dropped when the workflow changes.
  useEffect(
    () => () => {
      olderRequest.current?.abort();
      olderRequest.current = null;
    },
    [firstPageLoader],
  );

  const firstRuns = firstPage.data?.runs;
  const items = useMemo(() => mergeRunPages(firstRuns ?? [], older.runs), [firstRuns, older.runs]);
  const hasMore = older.pageCount > 1 ? older.hasMore : (firstPage.data?.hasMore ?? false);

  const loadOlder = useCallback(async () => {
    if (!projectId || !workflowId || !firstPageLoader || olderRequest.current || !hasMore) return;
    const page = older.pageCount + 1;
    const controller = new AbortController();
    olderRequest.current = controller;
    setOlderPages({ ...older, owner: firstPageLoader, isLoading: true, errorMessage: null });
    try {
      const result = await fetchWorkflowRuns(projectId, workflowId, {
        page,
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      setOlderPages({
        owner: firstPageLoader,
        runs: [...older.runs, ...result.runs],
        pageCount: page,
        hasMore: result.hasMore,
        isLoading: false,
        errorMessage: null,
      });
    } catch (thrownError) {
      if (controller.signal.aborted) return;
      const error = toAppError(thrownError);
      reportError(error, { action: "history/loadOlderRuns" });
      setOlderPages({
        ...older,
        owner: firstPageLoader,
        isLoading: false,
        errorMessage: error.message,
      });
    } finally {
      if (olderRequest.current === controller) olderRequest.current = null;
    }
  }, [firstPageLoader, hasMore, older, projectId, workflowId]);

  const { reload: reloadFirstPage, refresh } = firstPage;
  /** Back to the newest runs only, read again. */
  const reload = useCallback(() => {
    olderRequest.current?.abort();
    olderRequest.current = null;
    setOlderPages(NO_OLDER_PAGES);
    reloadFirstPage();
  }, [reloadFirstPage]);

  return {
    status: firstPage.status,
    errorMessage: firstPage.errorMessage,
    items,
    /** Pages read so far, the first included. */
    pageCount: older.pageCount,
    hasMore,
    isLoadingOlder: older.isLoading,
    olderErrorMessage: older.errorMessage,
    loadOlder,
    reload,
    refresh,
  };
}
