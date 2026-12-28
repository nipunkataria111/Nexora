import { useId } from "react";
import { useActionAccess } from "../../../authorization";
import { Badge } from "../../../components/Badge";
import { Button } from "../../../components/Button";
import { DataTable, type DataTableColumn } from "../../../components/DataTable";
import { DefinitionList, type DefinitionItem } from "../../../components/DefinitionList";
import { Modal } from "../../../components/Modal";
import { EMPTY_VALUE, formatDateTime } from "../../../utils/formatters";
import { CAN_DELETE_DOCUMENTS } from "../documentsAccess";
import { formatStatusLabel, getStatusTone } from "../documentsLabels";
import type { DocumentVersion, ProjectDocument } from "../types";
import styles from "./DocumentDetailDrawer.module.scss";

interface DocumentDetailDrawerProps {
  document: ProjectDocument;
  onClose: () => void;
  onDelete: (document: ProjectDocument) => void;
}

function buildDetailItems(document: ProjectDocument): DefinitionItem[] {
  return [
    { term: "Source", description: document.sourceKey || EMPTY_VALUE },
    {
      term: "Current version",
      description:
        document.currentVersionNo === null ? EMPTY_VALUE : `v${document.currentVersionNo}`,
    },
    { term: "Added", description: formatDateTime(document.createdAt) },
    { term: "Document ID", description: <span className={styles.mono}>{document.id}</span> },
  ];
}

const VERSION_COLUMNS: DataTableColumn<DocumentVersion>[] = [
  { id: "version", header: "Version", renderCell: (version) => `v${version.versionNo}` },
  {
    id: "status",
    header: "Status",
    renderCell: (version) => (
      <Badge tone={getStatusTone(version.status)}>{formatStatusLabel(version.status)}</Badge>
    ),
  },
  { id: "created", header: "Added", renderCell: (version) => formatDateTime(version.createdAt) },
  {
    id: "ingested",
    header: "Ingested",
    renderCell: (version) => formatDateTime(version.ingestedAt),
  },
];

/** A document's details and the versions RAG holds for it. */
export function DocumentDetailDrawer({ document, onClose, onDelete }: DocumentDetailDrawerProps) {
  const deleteAccess = useActionAccess(CAN_DELETE_DOCUMENTS);
  const versionsTitleId = useId();

  return (
    <Modal
      variant="drawer"
      title={document.name}
      subtitle={
        <Badge tone={getStatusTone(document.status)}>{formatStatusLabel(document.status)}</Badge>
      }
      closeLabel="Close document details"
      onClose={onClose}
      footerEnd={
        <Button
          variant="danger"
          leadingIcon="trash-danger"
          onClick={() => onDelete(document)}
          {...deleteAccess.buttonProps}
        >
          Delete
        </Button>
      }
    >
      <div className={styles.sections}>
        <DefinitionList label="Document details" items={buildDetailItems(document)} columns={2} />

        <section className={styles.section} aria-labelledby={versionsTitleId}>
          <h3 id={versionsTitleId} className={styles.sectionTitle}>
            Versions
          </h3>
          <DataTable
            isEmbedded
            caption={`Versions of ${document.name}`}
            columns={VERSION_COLUMNS}
            rows={document.versions}
            getRowKey={(version) => String(version.versionNo)}
            isLoading={false}
            loadingMessage=""
            emptyMessage="No versions yet."
          />
        </section>
      </div>
    </Modal>
  );
}
