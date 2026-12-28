import { Button } from "../../../components/Button";
import { ConfirmDialog } from "../../../components/ConfirmDialog";
import { SearchInput } from "../../../components/SearchInput";
import { SelectInput } from "../../../components/SelectInput";
import { StatusMessage } from "../../../components/StatusMessage";
import { PageHeader } from "../../../layouts/AppShell/PageHeader";
import { useProjectScope } from "../../projects";
import { useDocumentDownload } from "../hooks/useDocumentDownload";
import { useKnowledgeDocuments } from "../hooks/useKnowledgeDocuments";
import {
  KNOWLEDGE_DESCRIPTION,
  KNOWLEDGE_EMPTY_MESSAGE,
  KNOWLEDGE_LOADING_MESSAGE,
  KNOWLEDGE_NO_MATCH_MESSAGE,
  KNOWLEDGE_NO_PROJECT_MESSAGE,
  KNOWLEDGE_TITLE,
} from "../knowledgeLabels";
import { KnowledgeDocumentDrawer } from "./KnowledgeDocumentDrawer";
import { KnowledgeTable } from "./KnowledgeTable";
import styles from "./KnowledgeView.module.scss";

interface KnowledgeViewProps {
  breadcrumbTrail: readonly string[];
}

/** The approved documents of the project chosen in the top bar, as a table with search and filters. */
export function KnowledgeView({ breadcrumbTrail }: KnowledgeViewProps) {
  const { projectId, isResolving } = useProjectScope();

  return (
    <>
      <PageHeader
        breadcrumbTrail={breadcrumbTrail}
        title={KNOWLEDGE_TITLE}
        description={KNOWLEDGE_DESCRIPTION}
      />
      {/* Keyed by project: switching starts afresh, so nothing of the last project stays. */}
      {projectId ? (
        <ProjectKnowledge key={projectId} projectId={projectId} />
      ) : isResolving ? (
        <StatusMessage tone="loading" message={KNOWLEDGE_LOADING_MESSAGE} />
      ) : (
        <p className={styles.empty} role="status">
          {KNOWLEDGE_NO_PROJECT_MESSAGE}
        </p>
      )}
    </>
  );
}

function ProjectKnowledge({ projectId }: { projectId: string }) {
  const knowledge = useKnowledgeDocuments(projectId);
  const { download, downloadingIds } = useDocumentDownload();
  const isEmpty =
    !knowledge.isLoading && !knowledge.errorMessage && knowledge.documents.length === 0;

  return (
    <>
      <div className={styles.toolbar} role="search" aria-label="Filter knowledge documents">
        <SearchInput
          label="Search knowledge"
          placeholder="Search by document title"
          value={knowledge.searchText}
          className={styles.search}
          onChange={(event) => knowledge.setSearchText(event.target.value)}
        />
        <div className={styles.filter}>
          <SelectInput
            aria-label="Filter by workflow"
            options={knowledge.workflowOptions}
            value={knowledge.workflowFilter}
            onValueChange={knowledge.setWorkflowFilter}
          />
        </div>
      </div>

      {knowledge.workflowsErrorMessage && (
        <StatusMessage
          tone="error"
          message={`Workflows could not be loaded. ${knowledge.workflowsErrorMessage}`}
          retryLabel="Reload workflows"
          onRetry={knowledge.reloadWorkflows}
        />
      )}
      {knowledge.isLoading && <StatusMessage tone="loading" message={KNOWLEDGE_LOADING_MESSAGE} />}
      {knowledge.errorMessage && (
        <StatusMessage
          tone="error"
          message={knowledge.errorMessage}
          retryLabel="Try again"
          onRetry={knowledge.reload}
        />
      )}
      {isEmpty && (
        <p className={styles.empty} role="status">
          {knowledge.hasFilters ? KNOWLEDGE_NO_MATCH_MESSAGE : KNOWLEDGE_EMPTY_MESSAGE}
        </p>
      )}

      {knowledge.documents.length > 0 && (
        <KnowledgeTable
          documents={knowledge.documents}
          downloadingIds={downloadingIds}
          onView={knowledge.viewDocument}
          onDownload={download}
          onRename={knowledge.renameDocument}
        />
      )}

      {knowledge.hasMore && (
        <div className={styles.more}>
          <Button isLoading={knowledge.isLoadingMore} onClick={knowledge.loadMore}>
            Load more
          </Button>
        </div>
      )}

      {knowledge.viewedId && (
        <KnowledgeDocumentDrawer
          key={knowledge.viewedId}
          summary={knowledge.viewedSummary}
          detail={knowledge.detail}
          onClose={knowledge.closeDocument}
          onDelete={(document) => {
            knowledge.closeDocument();
            knowledge.requestDelete(document);
          }}
        />
      )}

      {knowledge.pendingDeletion && (
        <ConfirmDialog
          title="Remove from Knowledge?"
          message={`${knowledge.pendingDeletion.title} will be removed from Knowledge. The workflow run it came from is not changed, and it can be approved again.`}
          confirmLabel="Remove"
          cancelLabel="Cancel"
          closeLabel="Close"
          isConfirming={knowledge.isDeleting}
          onConfirm={knowledge.confirmDelete}
          onCancel={knowledge.cancelDelete}
        />
      )}
    </>
  );
}
