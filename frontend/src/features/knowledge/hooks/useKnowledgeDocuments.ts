import { useCallback, useMemo, useState } from "react";
import { reportError, toAppError } from "../../../errors";
import { useDebouncedValue } from "../../../hooks/useDebouncedValue";
import { useAppDispatch } from "../../../store/hooks";
import { useAsyncResource, type ResourceLoader } from "../../history/hooks/useAsyncResource";
import { toastShown } from "../../notifications";
import { fetchWorkflows, type WorkflowSummary } from "../../workflows";
import {
  deleteKnowledgeDocument,
  fetchKnowledgeDocument,
  fetchKnowledgeDocuments,
  renameKnowledgeDocument,
} from "../api/knowledgeApi";
import { ALL_FILTER_VALUE, SEARCH_DEBOUNCE_MS } from "../knowledgeLabels";
import type { KnowledgeDocument, KnowledgePage } from "../types";

interface LoadedMore {
  /** The first page these were loaded after; a new first page (other filters) drops them. */
  base: KnowledgePage;
  documents: KnowledgeDocument[];
  nextCursor: string | null;
}

/**
 * The Knowledge screen of one project (mount it anew for another): approved documents read from the backend (never from local state),
 * searched and filtered by the server, paged with "Load more", plus opening one in full,
 * renaming and deleting one.
 */
export function useKnowledgeDocuments(projectId: string) {
  const dispatch = useAppDispatch();
  const [searchText, setSearchText] = useState("");
  const [workflowFilter, setWorkflowFilter] = useState(ALL_FILTER_VALUE);
  const [more, setMore] = useState<LoadedMore | null>(null);
  const [isLoadingMore, setIsLoadingMore] = useState(false);
  const [viewedId, setViewedId] = useState<string | null>(null);
  const [pendingDeletion, setPendingDeletion] = useState<KnowledgeDocument | null>(null);
  const [isDeleting, setIsDeleting] = useState(false);
  // Titles saved since the list was read, shown without reading it (and its later pages) again.
  const [renamed, setRenamed] = useState<ReadonlyMap<string, string>>(new Map());
  const search = useDebouncedValue(searchText, SEARCH_DEBOUNCE_MS);

  const loader = useMemo<ResourceLoader<KnowledgePage>>(
    () => async (signal) => {
      return fetchKnowledgeDocuments(
        {
          search,
          projectId,
          workflowId: workflowFilter === ALL_FILTER_VALUE ? undefined : workflowFilter,
        },
        signal,
      );
    },
    [search, projectId, workflowFilter],
  );
  const firstPage = useAsyncResource(loader);
  const loaded = more && more.base === firstPage.data ? more : null;
  const withNewTitle = useCallback(
    (document: KnowledgeDocument) => {
      const title = renamed.get(document.id);
      return title ? { ...document, title } : document;
    },
    [renamed],
  );
  const documents = useMemo(
    () =>
      firstPage.data
        ? [...firstPage.data.documents, ...(loaded?.documents ?? [])].map(withNewTitle)
        : [],
    [firstPage.data, loaded, withNewTitle],
  );
  const nextCursor = loaded ? loaded.nextCursor : (firstPage.data?.nextCursor ?? null);

  async function loadMore() {
    const base = firstPage.data;
    if (!base || !nextCursor || isLoadingMore) return;
    setIsLoadingMore(true);
    try {
      const page = await fetchKnowledgeDocuments({
        search,
        cursor: nextCursor,
        projectId,
        workflowId: workflowFilter === ALL_FILTER_VALUE ? undefined : workflowFilter,
      });
      setMore({
        base,
        documents: [...(loaded?.documents ?? []), ...page.documents],
        nextCursor: page.nextCursor,
      });
    } catch (thrownError) {
      const appError = toAppError(thrownError);
      reportError(appError, { action: "loadMoreKnowledge" });
      dispatch(toastShown(appError.message, "error"));
    } finally {
      setIsLoadingMore(false);
    }
  }

  const detailLoader = useMemo<ResourceLoader<KnowledgeDocument> | null>(
    () => (viewedId ? (signal) => fetchKnowledgeDocument(viewedId, signal) : null),
    [viewedId],
  );
  const detail = useAsyncResource(detailLoader);

  async function renameDocument(target: KnowledgeDocument, title: string) {
    const saved = await renameKnowledgeDocument(target.id, title);
    setRenamed((titles) => new Map(titles).set(saved.id, saved.title));
  }

  async function confirmDelete() {
    if (!pendingDeletion) return;
    const target = pendingDeletion;
    setIsDeleting(true);
    try {
      await deleteKnowledgeDocument(target.id);
      dispatch(toastShown(`${target.title} was removed from Knowledge.`, "success"));
      setViewedId((id) => (id === target.id ? null : id));
    } catch (thrownError) {
      const appError = toAppError(thrownError);
      reportError(appError, { action: "deleteKnowledgeDocument" });
      dispatch(toastShown(appError.message, "error"));
    } finally {
      setPendingDeletion(null);
      setIsDeleting(false);
      firstPage.reload();
    }
  }

  // Every workflow of the project, whether or not anything was saved from it.
  const workflowsLoader = useMemo<ResourceLoader<WorkflowSummary[]>>(
    () => () => fetchWorkflows(projectId),
    [projectId],
  );
  const workflows = useAsyncResource(workflowsLoader);
  const workflowOptions = useMemo(
    () => [
      { value: ALL_FILTER_VALUE, label: "All workflows" },
      ...(workflows.data ?? [])
        .map((workflow) => ({ value: workflow.id, label: workflow.name }))
        .sort((first, second) => first.label.localeCompare(second.label)),
    ],
    [workflows.data],
  );
  const hasFilters = Boolean(search.trim()) || workflowFilter !== ALL_FILTER_VALUE;

  return {
    documents,
    isLoading: firstPage.status === "loading",
    errorMessage: firstPage.errorMessage,
    reload: firstPage.reload,
    hasFilters,
    searchText,
    setSearchText,
    workflowFilter,
    setWorkflowFilter,
    workflowOptions,
    workflowsErrorMessage: workflows.errorMessage,
    reloadWorkflows: workflows.reload,
    hasMore: nextCursor !== null,
    isLoadingMore,
    loadMore: () => void loadMore(),
    viewedSummary: documents.find((document) => document.id === viewedId) ?? null,
    viewedId,
    viewDocument: (document: KnowledgeDocument) => setViewedId(document.id),
    closeDocument: useCallback(() => setViewedId(null), []),
    // The open document may have been read before a rename finished.
    detail: detail.data ? { ...detail, data: withNewTitle(detail.data) } : detail,
    renameDocument,
    pendingDeletion,
    requestDelete: setPendingDeletion,
    cancelDelete: () => setPendingDeletion(null),
    isDeleting,
    confirmDelete: () => void confirmDelete(),
  };
}
