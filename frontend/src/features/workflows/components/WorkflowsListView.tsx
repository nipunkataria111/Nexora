import { requireAction, useActionAccess } from "../../../authorization";
import { useState } from "react";
import { useNavigate } from "react-router";
import { Button } from "../../../components/Button";
import { ConfirmDialog } from "../../../components/ConfirmDialog";
import { SearchInput } from "../../../components/SearchInput";
import { SelectInput } from "../../../components/SelectInput";
import { PageHeader } from "../../../layouts/AppShell/PageHeader";
import { useWorkflowsList } from "../hooks/useWorkflowsList";
import { STATUS_FILTER_OPTIONS } from "../workflowLabels";
import { buildWorkflowDetailPath } from "../workflowRoutes";
import type { WorkflowDetailLocationState } from "./WorkflowDetailView";
import { CopyWorkflowModal } from "./CopyWorkflowModal";
import { CreateWorkflowModal } from "./CreateWorkflowModal";
import { WorkflowsTable } from "./WorkflowsTable";
import styles from "./WorkflowsListView.module.scss";

interface WorkflowsListViewProps {
  breadcrumbTrail: readonly string[];
}

export function WorkflowsListView({ breadcrumbTrail }: WorkflowsListViewProps) {
  // Each action is allowed or not by the backend, on its own (creating, duplicating, activating, deleting).
  const createAccess = useActionAccess(requireAction("workflow.create"));
  const navigate = useNavigate();
  const [isCreateOpen, setIsCreateOpen] = useState(false);
  const {
    totalCount,
    visibleWorkflows,
    isLoading,
    errorMessage,
    reloadList,
    searchText,
    setSearchText,
    statusFilter,
    setStatusFilter,
    existingNames,
    busyWorkflowId,
    pendingCopy,
    requestCopy,
    cancelCopy,
    confirmCopy,
    isCopying,
    toggleStatus,
    pendingDeletion,
    requestDelete,
    cancelDelete,
    isDeleting,
    confirmDelete,
  } = useWorkflowsList();

  const emptyMessage =
    totalCount === 0
      ? "No workflows yet. Create one to get started."
      : "No workflows match your search or filters.";

  return (
    <>
      <PageHeader
        breadcrumbTrail={breadcrumbTrail}
        title="Workflows"
        description="Design, validate and govern the automated workflows of the active project."
        actions={
          <Button
            variant="primary"
            leadingIcon="plus"
            onClick={() => setIsCreateOpen(true)}
            {...createAccess.buttonProps}
          >
            Create workflow
          </Button>
        }
      />

      <div className={styles.toolbar}>
        <SearchInput
          label="Search workflows"
          placeholder="Search workflows"
          value={searchText}
          className={styles.search}
          onChange={(event) => setSearchText(event.target.value)}
        />
        <div className={styles.statusFilter}>
          <SelectInput
            aria-label="Filter by status"
            options={STATUS_FILTER_OPTIONS}
            value={statusFilter}
            onValueChange={setStatusFilter}
          />
        </div>
        {!isLoading && !errorMessage && (
          <p className={styles.count} aria-live="polite">
            {`${visibleWorkflows.length} of ${totalCount} workflows`}
          </p>
        )}
      </div>

      <div className={styles.results}>
        <WorkflowsTable
          workflows={visibleWorkflows}
          isLoading={isLoading}
          errorMessage={errorMessage}
          emptyMessage={emptyMessage}
          onRetry={reloadList}
          busyWorkflowId={busyWorkflowId}
          onDuplicate={requestCopy}
          onToggleStatus={toggleStatus}
          onDelete={requestDelete}
        />
      </div>

      {isCreateOpen && (
        <CreateWorkflowModal
          existingNames={existingNames}
          onClose={() => setIsCreateOpen(false)}
          onCreated={(createdWorkflow, workflowTypeId) => {
            const state: WorkflowDetailLocationState = { startInEditMode: true, workflowTypeId };
            navigate(buildWorkflowDetailPath(createdWorkflow.id), { state });
          }}
        />
      )}

      {pendingCopy && (
        <CopyWorkflowModal
          workflow={pendingCopy}
          isCopying={isCopying}
          onCopy={confirmCopy}
          onClose={cancelCopy}
        />
      )}

      {pendingDeletion && (
        <ConfirmDialog
          title="Delete workflow?"
          message={`${pendingDeletion.name} will be removed from every project it's assigned to. Its run history is kept. This can't be undone.`}
          confirmLabel="Delete"
          cancelLabel="Cancel"
          closeLabel="Close"
          isConfirming={isDeleting}
          onConfirm={confirmDelete}
          onCancel={cancelDelete}
        />
      )}
    </>
  );
}
