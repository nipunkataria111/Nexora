import { Button } from "../../../components/Button";
import { DefinitionList, type DefinitionItem } from "../../../components/DefinitionList";
import { Modal } from "../../../components/Modal";
import { StatusMessage } from "../../../components/StatusMessage";
import { formatDateTime } from "../../../utils/formatters";
import type { AsyncResourceState } from "../../history/hooks/useAsyncResource";
import type { KnowledgeDocument } from "../types";
import { DrawerResizeHandle } from "./DrawerResizeHandle";
import { KnowledgeContent } from "./KnowledgeContent";
import { useDrawerWidth } from "./useDrawerWidth";
import styles from "./KnowledgeDocumentDrawer.module.scss";

interface KnowledgeDocumentDrawerProps {
  /** What the list already knows: the drawer shows it while the complete document loads. */
  summary: KnowledgeDocument | null;
  detail: AsyncResourceState<KnowledgeDocument> & { reload: () => void };
  onClose: () => void;
  onDelete: (document: KnowledgeDocument) => void;
}

function details(document: KnowledgeDocument): DefinitionItem[] {
  return [
    { term: "Workflow", description: document.workflowName },
    { term: "Approved", description: formatDateTime(document.approvedAt) },
  ];
}

/** One approved document in full, with where it came from. */
export function KnowledgeDocumentDrawer({
  summary,
  detail,
  onClose,
  onDelete,
}: KnowledgeDocumentDrawerProps) {
  const document = detail.data ?? summary;
  const [width, setWidth] = useDrawerWidth();
  return (
    <Modal
      variant="drawer"
      drawerWidth={width}
      edgeHandle={<DrawerResizeHandle width={width} onResize={setWidth} />}
      title={document?.title ?? "Document"}
      closeLabel="Close document"
      onClose={onClose}
      footerEnd={
        detail.data && (
          <Button variant="danger" leadingIcon="trash-danger" onClick={() => onDelete(detail.data)}>
            Delete
          </Button>
        )
      }
    >
      <div className={styles.sections}>
        {document && (
          <DefinitionList label="Document details" items={details(document)} columns={2} />
        )}
        {detail.status === "loading" && (
          <StatusMessage tone="loading" message="Loading document…" />
        )}
        {detail.status === "failed" && (
          <StatusMessage
            tone="error"
            message={detail.errorMessage}
            retryLabel="Try again"
            onRetry={detail.reload}
          />
        )}
        {detail.data && <KnowledgeContent document={detail.data} />}
      </div>
    </Modal>
  );
}
