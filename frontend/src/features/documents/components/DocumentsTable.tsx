import { useActionAccess } from "../../../authorization";
import { Badge } from "../../../components/Badge";
import { DataTable, type DataTableColumn, type DataTableSort } from "../../../components/DataTable";
import { IconButton } from "../../../components/IconButton";
import { EMPTY_VALUE, formatDate } from "../../../utils/formatters";
import { CAN_DELETE_DOCUMENTS } from "../documentsAccess";
import { DOCUMENTS_LOADING_MESSAGE, formatStatusLabel, getStatusTone } from "../documentsLabels";
import type { ProjectDocument } from "../types";
import styles from "./DocumentsTable.module.scss";

interface DocumentsTableProps {
  documents: readonly ProjectDocument[];
  isLoading: boolean;
  errorMessage: string | null;
  emptyMessage: string;
  onRetry: () => void;
  sort: DataTableSort;
  onSortChange: (columnId: string) => void;
  onView: (document: ProjectDocument) => void;
  onDelete: (document: ProjectDocument) => void;
}

export function DocumentsTable({
  documents,
  isLoading,
  errorMessage,
  emptyMessage,
  onRetry,
  sort,
  onSortChange,
  onView,
  onDelete,
}: DocumentsTableProps) {
  const deleteAccess = useActionAccess(CAN_DELETE_DOCUMENTS);
  const columns: DataTableColumn<ProjectDocument>[] = [
    {
      id: "name",
      header: "Document",
      isSortable: true,
      renderCell: (document) => (
        <div className={styles.nameCell}>
          <span className={styles.documentName}>{document.name}</span>
          {document.sourceKey && document.sourceKey !== document.name && (
            <span className={styles.sourceKey}>{document.sourceKey}</span>
          )}
        </div>
      ),
    },
    {
      id: "status",
      header: "Status",
      isSortable: true,
      renderCell: (document) => (
        <Badge tone={getStatusTone(document.status)}>{formatStatusLabel(document.status)}</Badge>
      ),
    },
    {
      id: "versions",
      header: "Current version",
      renderCell: (document) =>
        document.currentVersionNo === null ? EMPTY_VALUE : `v${document.currentVersionNo}`,
    },
    {
      id: "created",
      header: "Added",
      isSortable: true,
      renderCell: (document) => formatDate(document.createdAt),
    },
    {
      id: "actions",
      header: "Actions",
      align: "end",
      renderCell: (document) => (
        <div className={styles.actions}>
          <IconButton icon="eye" label={`View ${document.name}`} onClick={() => onView(document)} />
          <IconButton
            icon="trash-danger"
            label={`Delete ${document.name}`}
            className={styles.deleteAction}
            onClick={() => onDelete(document)}
            {...deleteAccess.buttonProps}
          />
        </div>
      ),
    },
  ];

  return (
    <DataTable
      caption="Documents"
      columns={columns}
      rows={documents}
      getRowKey={(document) => document.id}
      isLoading={isLoading}
      loadingMessage={DOCUMENTS_LOADING_MESSAGE}
      emptyMessage={emptyMessage}
      errorMessage={errorMessage}
      retryLabel="Try again"
      onRetry={onRetry}
      sort={sort}
      onSortChange={onSortChange}
    />
  );
}
