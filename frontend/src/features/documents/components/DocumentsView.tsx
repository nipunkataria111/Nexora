import { ConfirmDialog } from "../../../components/ConfirmDialog";
import { Pagination } from "../../../components/Pagination";
import { SearchInput } from "../../../components/SearchInput";
import { SelectInput } from "../../../components/SelectInput";
import { PageHeader } from "../../../layouts/AppShell/PageHeader";
import {
  DOCUMENTS_DESCRIPTION,
  DOCUMENTS_EMPTY_MESSAGE,
  DOCUMENTS_NO_MATCH_MESSAGE,
  DOCUMENTS_NO_PROJECT_MESSAGE,
  DOCUMENTS_TITLE,
} from "../documentsLabels";
import { useProjectDocuments } from "../hooks/useProjectDocuments";
import type { ProjectDocument } from "../types";
import { DocumentDetailDrawer } from "./DocumentDetailDrawer";
import styles from "./DocumentsView.module.scss";
import { DocumentsTable } from "./DocumentsTable";

interface DocumentsViewProps {
  breadcrumbTrail: readonly string[];
}

function pickEmptyMessage(hasProject: boolean, totalCount: number): string {
  if (!hasProject) return DOCUMENTS_NO_PROJECT_MESSAGE;
  return totalCount === 0 ? DOCUMENTS_EMPTY_MESSAGE : DOCUMENTS_NO_MATCH_MESSAGE;
}

/** The active project's documents: search, filter, view and delete. */
export function DocumentsView({ breadcrumbTrail }: DocumentsViewProps) {
  const documents = useProjectDocuments();
  const { table } = documents;

  /** The drawer closes first, so the confirmation isn't stacked on top of it. */
  function deleteFromDrawer(document: ProjectDocument) {
    documents.closeDocument();
    documents.requestDelete(document);
  }

  return (
    <>
      <PageHeader
        breadcrumbTrail={breadcrumbTrail}
        title={DOCUMENTS_TITLE}
        description={DOCUMENTS_DESCRIPTION}
      />

      <div className={styles.toolbar} role="search" aria-label="Filter documents">
        <SearchInput
          label="Search documents"
          placeholder="Search by document name"
          value={documents.searchText}
          className={styles.search}
          onChange={(event) => documents.setSearchText(event.target.value)}
        />
        <div className={styles.filter}>
          <SelectInput
            aria-label="Filter by status"
            options={documents.statusOptions}
            value={documents.statusFilter}
            onValueChange={documents.setStatusFilter}
          />
        </div>
      </div>

      <DocumentsTable
        documents={table.pageRows}
        isLoading={documents.isLoading}
        errorMessage={documents.errorMessage}
        emptyMessage={pickEmptyMessage(documents.hasProject, documents.totalCount)}
        onRetry={documents.reload}
        sort={table.sort}
        onSortChange={table.toggleSort}
        onView={documents.viewDocument}
        onDelete={documents.requestDelete}
      />
      <Pagination
        itemLabel="documents"
        page={table.page}
        pageSize={table.pageSize}
        totalItems={table.totalRows}
        onPageChange={table.setPage}
      />

      {documents.viewedDocument && (
        <DocumentDetailDrawer
          key={documents.viewedDocument.id}
          document={documents.viewedDocument}
          onClose={documents.closeDocument}
          onDelete={deleteFromDrawer}
        />
      )}

      {documents.pendingDeletion && (
        <ConfirmDialog
          title="Delete document?"
          message={`${documents.pendingDeletion.name} will be removed from this project's documents, and agents will no longer be able to search it. This can't be undone.`}
          confirmLabel="Delete"
          cancelLabel="Cancel"
          closeLabel="Close"
          isConfirming={documents.isDeleting}
          onConfirm={documents.confirmDelete}
          onCancel={documents.cancelDelete}
        />
      )}
    </>
  );
}
