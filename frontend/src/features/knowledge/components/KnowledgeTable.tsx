import { Button } from "../../../components/Button";
import { DownloadMenu } from "../../../components/DownloadMenu";
import { Icon } from "../../../components/Icon";
import { formatDateTime } from "../../../utils/formatters";
import type { DownloadFormat } from "../services/documentDownload";
import type { KnowledgeDocument } from "../types";
import { EditableTitle } from "./EditableTitle";
import styles from "./KnowledgeTable.module.scss";

interface KnowledgeTableProps {
  documents: readonly KnowledgeDocument[];
  downloadingIds: ReadonlySet<string>;
  onView: (document: KnowledgeDocument) => void;
  onDownload: (document: KnowledgeDocument, format: DownloadFormat) => void;
  onRename: (document: KnowledgeDocument, title: string) => Promise<void>;
}

/**
 * The approved documents, one per row; on a narrow screen each row stacks. Not `DataTable`: that
 * one clips its contents, which would cut off the download menu of the last rows.
 */
export function KnowledgeTable({
  documents,
  downloadingIds,
  onView,
  onDownload,
  onRename,
}: KnowledgeTableProps) {
  return (
    <table className={styles.table}>
      <caption className={styles.caption}>Knowledge documents</caption>
      <thead className={styles.head}>
        <tr>
          <th scope="col">Document</th>
          <th scope="col" className={styles.workflowColumn}>
            Workflow
          </th>
          <th scope="col" className={styles.approvedColumn}>
            Approved
          </th>
          <th scope="col" className={styles.actionsColumn}>
            Actions
          </th>
        </tr>
      </thead>
      <tbody>
        {documents.map((document) => (
          <tr key={document.id}>
            <th scope="row">
              <div className={styles.document}>
                <Icon name="file" size="md" className={styles.documentIcon} />
                <div className={styles.documentText}>
                  <EditableTitle
                    title={document.title}
                    onRename={(title) => onRename(document, title)}
                  />
                  <span className={styles.preview}>{document.preview}</span>
                </div>
              </div>
            </th>
            <td>{document.workflowName}</td>
            <td>{formatDateTime(document.approvedAt)}</td>
            <td>
              <div className={styles.actions}>
                <Button
                  size="sm"
                  leadingIcon="eye"
                  aria-label={`View document ${document.title}`}
                  onClick={() => onView(document)}
                >
                  View
                </Button>
                <DownloadMenu
                  label="Download"
                  icon="download"
                  triggerLabel={`Download ${document.title}`}
                  menuLabel={`Download ${document.title} as`}
                  isBusy={downloadingIds.has(document.id)}
                  choices={[
                    {
                      id: "pdf",
                      label: "Download as PDF",
                      fileType: ".pdf",
                      onSelect: () => onDownload(document, "pdf"),
                    },
                    {
                      id: "markdown",
                      label: "Download as Markdown",
                      fileType: ".md",
                      onSelect: () => onDownload(document, "markdown"),
                    },
                  ]}
                />
              </div>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
