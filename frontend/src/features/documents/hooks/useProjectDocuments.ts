import { useMemo, useState } from "react";
import { reportError, toAppError } from "../../../errors";
import { useClientTable } from "../../../hooks/useClientTable";
import { useDebouncedValue } from "../../../hooks/useDebouncedValue";
import { useAppDispatch } from "../../../store/hooks";
import { useAsyncResource, type ResourceLoader } from "../../history/hooks/useAsyncResource";
import { toastShown } from "../../notifications";
import { useProjectScope } from "../../projects";
import { deleteProjectDocument, fetchProjectDocuments } from "../api/documentsApi";
import {
  ALL_FILTER_VALUE,
  compareText,
  formatStatusLabel,
  matchesSearch,
  SEARCH_DEBOUNCE_MS,
  TABLE_PAGE_SIZE,
} from "../documentsLabels";
import type { ProjectDocument } from "../types";

const COMPARERS = {
  name: (first: ProjectDocument, second: ProjectDocument) => compareText(first.name, second.name),
  status: (first: ProjectDocument, second: ProjectDocument) =>
    compareText(first.status, second.status),
  created: (first: ProjectDocument, second: ProjectDocument) =>
    compareText(first.createdAt, second.createdAt),
};

const NO_DOCUMENTS: readonly ProjectDocument[] = [];

/**
 * The Documents screen: the active project's documents, searched, filtered, sorted and paged in
 * memory, plus viewing one and deleting one. Switching project in the top bar loads that
 * project's documents.
 */
export function useProjectDocuments() {
  const dispatch = useAppDispatch();
  const { projectId, isResolving } = useProjectScope();
  const [searchText, setSearchText] = useState("");
  const [statusFilter, setStatusFilter] = useState(ALL_FILTER_VALUE);
  const [viewedDocumentId, setViewedDocumentId] = useState<string | null>(null);
  const [pendingDeletion, setPendingDeletion] = useState<ProjectDocument | null>(null);
  const [isDeleting, setIsDeleting] = useState(false);
  const debouncedSearchText = useDebouncedValue(searchText, SEARCH_DEBOUNCE_MS);

  const loader = useMemo<ResourceLoader<ProjectDocument[]> | null>(
    () => (projectId && !isResolving ? (signal) => fetchProjectDocuments(projectId, signal) : null),
    [isResolving, projectId],
  );
  const documentList = useAsyncResource(loader);
  const documents = documentList.data ?? NO_DOCUMENTS;

  const statusOptions = useMemo(() => {
    const statuses = [...new Set(documents.map((document) => document.status).filter(Boolean))];
    return [
      { value: ALL_FILTER_VALUE, label: "All statuses" },
      ...statuses
        .sort(compareText)
        .map((status) => ({ value: status, label: formatStatusLabel(status) })),
    ];
  }, [documents]);
  // A filter on a status that is no longer listed (its last document was deleted) shows nothing,
  // so it falls back to all.
  const activeStatusFilter = statusOptions.some((option) => option.value === statusFilter)
    ? statusFilter
    : ALL_FILTER_VALUE;

  const visibleDocuments = useMemo(
    () =>
      documents.filter(
        (document) =>
          matchesSearch(document, debouncedSearchText) &&
          (activeStatusFilter === ALL_FILTER_VALUE || document.status === activeStatusFilter),
      ),
    [activeStatusFilter, debouncedSearchText, documents],
  );
  const table = useClientTable({
    rows: visibleDocuments,
    comparers: COMPARERS,
    initialSort: { columnId: "created", direction: "descending" },
    pageSize: TABLE_PAGE_SIZE,
    resetKey: `${projectId ?? ""}|${debouncedSearchText}|${activeStatusFilter}`,
  });

  async function confirmDelete() {
    if (!pendingDeletion || !projectId) return;
    const documentToDelete = pendingDeletion;
    setIsDeleting(true);
    try {
      await deleteProjectDocument(projectId, documentToDelete.id);
      dispatch(toastShown(`${documentToDelete.name} was deleted.`, "success"));
      setViewedDocumentId((viewedId) => (viewedId === documentToDelete.id ? null : viewedId));
    } catch (thrownError) {
      const appError = toAppError(thrownError);
      reportError(appError, { action: "deleteDocument" });
      dispatch(toastShown(appError.message, "error"));
    } finally {
      setPendingDeletion(null);
      setIsDeleting(false);
      // Success or not, show what the project holds now (another person may have deleted it).
      documentList.refresh();
    }
  }

  return {
    hasProject: Boolean(projectId),
    totalCount: documents.length,
    isLoading: documentList.status === "loading" || isResolving,
    errorMessage: documentList.errorMessage,
    reload: documentList.reload,
    searchText,
    setSearchText,
    statusFilter: activeStatusFilter,
    setStatusFilter,
    statusOptions,
    table,
    viewedDocument: documents.find((document) => document.id === viewedDocumentId) ?? null,
    viewDocument: (document: ProjectDocument) => setViewedDocumentId(document.id),
    closeDocument: () => setViewedDocumentId(null),
    pendingDeletion,
    requestDelete: setPendingDeletion,
    cancelDelete: () => setPendingDeletion(null),
    isDeleting,
    confirmDelete: () => void confirmDelete(),
  };
}
