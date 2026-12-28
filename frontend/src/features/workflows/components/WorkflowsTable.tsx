import { Link } from "react-router";
import { Badge } from "../../../components/Badge";
import { DataTable, type DataTableColumn } from "../../../components/DataTable";
import { Icon } from "../../../components/Icon";
import { requireAction, useActionAccess } from "../../../authorization";
import { IconButton } from "../../../components/IconButton";
import type { WorkflowSummary } from "../types";
import { WORKFLOW_STATUS_DISPLAY } from "../workflowLabels";
import { buildWorkflowDetailPath } from "../workflowRoutes";
import styles from "./WorkflowsTable.module.scss";

interface WorkflowsTableProps {
  workflows: readonly WorkflowSummary[];
  isLoading: boolean;
  errorMessage: string | null;
  emptyMessage: string;
  onRetry: () => void;
  busyWorkflowId: string | null;
  onDuplicate: (workflow: WorkflowSummary) => void;
  onToggleStatus: (workflow: WorkflowSummary) => void;
  onDelete: (workflow: WorkflowSummary) => void;
}

function getToggleAction(workflow: WorkflowSummary) {
  return workflow.status === "active"
    ? { icon: "pause" as const, verb: "Deactivate" }
    : { icon: "play" as const, verb: "Activate" };
}

export function WorkflowsTable({
  workflows,
  isLoading,
  errorMessage,
  emptyMessage,
  onRetry,
  busyWorkflowId,
  onDuplicate,
  onToggleStatus,
  onDelete,
}: WorkflowsTableProps) {
  // The backend decides, per action, whether this user may do it; a control it would refuse is disabled, not hidden.
  const duplicateAccess = useActionAccess(requireAction("workflow.create"));
  const statusAccess = useActionAccess(requireAction("workflow.publish"));
  const deleteAccess = useActionAccess(requireAction("workflow.delete"));
  // The name link is stretched over its row so the whole row opens the workflow;
  // the action buttons sit above that link and keep their own click targets.
  const columns: DataTableColumn<WorkflowSummary>[] = [
    {
      id: "workflow",
      header: "Workflow",
      className: styles.workflowColumn,
      renderCell: (workflow) => (
        <div className={styles.workflowCell}>
          <Link to={buildWorkflowDetailPath(workflow.id)} className={styles.workflowName}>
            {workflow.name}
          </Link>
          <span className={styles.workflowDescription}>{workflow.description}</span>
        </div>
      ),
    },
    {
      id: "status",
      header: "Status",
      className: styles.statusColumn,
      renderCell: (workflow) => {
        const statusDisplay = WORKFLOW_STATUS_DISPLAY[workflow.status];
        return <Badge tone={statusDisplay.tone}>{statusDisplay.label}</Badge>;
      },
    },
    {
      id: "actions",
      header: "Actions",
      className: styles.actionsColumn,
      renderCell: (workflow) => {
        const toggleAction = getToggleAction(workflow);
        const isBusy = busyWorkflowId === workflow.id;
        return (
          <div className={styles.actions}>
            <Link
              to={buildWorkflowDetailPath(workflow.id)}
              aria-label={`Open ${workflow.name}`}
              title={`Open ${workflow.name}`}
              className={styles.actionLink}
            >
              <Icon name="external-link" size="md-plus" />
            </Link>
            <IconButton
              icon="copy"
              iconSize="md-plus"
              variant="compact"
              label={`Duplicate ${workflow.name}`}
              disabled={isBusy || !duplicateAccess.isAllowed}
              onClick={() => onDuplicate(workflow)}
            />
            <IconButton
              icon={toggleAction.icon}
              iconSize="md-plus"
              variant="compact"
              label={`${toggleAction.verb} ${workflow.name}`}
              disabled={isBusy || !statusAccess.isAllowed}
              onClick={() => onToggleStatus(workflow)}
            />
            <IconButton
              icon="trash-danger"
              iconSize="md-plus"
              variant="compact"
              label={`Delete ${workflow.name}`}
              className={styles.deleteAction}
              disabled={isBusy || !deleteAccess.isAllowed}
              onClick={() => onDelete(workflow)}
            />
          </div>
        );
      },
    },
  ];

  return (
    <DataTable
      caption="Workflows"
      columns={columns}
      rows={workflows}
      getRowKey={(workflow) => workflow.id}
      rowClassName={styles.linkedRow}
      isLoading={isLoading}
      loadingMessage="Loading workflows…"
      emptyMessage={emptyMessage}
      errorMessage={errorMessage}
      retryLabel="Try again"
      onRetry={onRetry}
    />
  );
}
