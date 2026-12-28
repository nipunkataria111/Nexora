import { Badge } from "../../../components/Badge";
import { DataTable, type DataTableColumn } from "../../../components/DataTable";
import { IconButton } from "../../../components/IconButton";
import {
  describeFailure,
  describeUnusable,
  STATE_BADGES,
  STATUSES_TO_REVIEW,
} from "../integrationLabels";
import type { Integration } from "../types";
import styles from "./IntegrationTable.module.scss";

interface IntegrationTableProps {
  integrations: readonly Integration[];
  selectedId: string;
  isLoading: boolean;
  errorMessage: string | null;
  canManage: boolean;
  onRetry: () => void;
  onView: (integrationId: string) => void;
  onEdit: (integrationId: string) => void;
  onDelete: (integrationId: string) => void;
}

function describeTools(integration: Integration): string {
  const active = integration.toolCounts.active ?? 0;
  const toReview = STATUSES_TO_REVIEW.reduce(
    (total, status) => total + (integration.toolCounts[status] ?? 0),
    0,
  );
  return toReview > 0 ? `${active} active, ${toReview} to review` : `${active} active`;
}

export function IntegrationTable({
  integrations,
  selectedId,
  isLoading,
  errorMessage,
  canManage,
  onRetry,
  onView,
  onEdit,
  onDelete,
}: IntegrationTableProps) {
  const columns: DataTableColumn<Integration>[] = [
    {
      id: "name",
      header: "Integration",
      renderCell: (integration) => (
        <div className={styles.stack}>
          <strong>{integration.name}</strong>
          <span className={styles.detail}>{integration.url}</span>
        </div>
      ),
    },
    {
      id: "state",
      header: "Status",
      renderCell: (integration) => {
        const badge = STATE_BADGES[integration.state];
        const explanation =
          describeFailure(integration.lastError) || describeUnusable(integration.problem);
        return (
          <div className={styles.stack}>
            <Badge tone={badge.tone}>{badge.label}</Badge>
            {explanation && <span className={styles.detail}>{explanation}</span>}
          </div>
        );
      },
    },
    { id: "tools", header: "Tools", renderCell: describeTools },
    {
      id: "actions",
      header: "Actions",
      align: "end",
      renderCell: (integration) => (
        <div className={styles.actions}>
          <IconButton
            icon="eye"
            label={`View ${integration.name}`}
            onClick={() => onView(integration.id)}
          />
          <IconButton
            icon="pencil"
            label={`Edit ${integration.name}`}
            disabled={!canManage}
            onClick={() => onEdit(integration.id)}
          />
          <IconButton
            icon="trash"
            label={`Delete ${integration.name}`}
            disabled={!canManage}
            onClick={() => onDelete(integration.id)}
          />
        </div>
      ),
    },
  ];

  return (
    <DataTable
      caption="Integrations"
      columns={columns}
      rows={integrations}
      getRowKey={(integration) => integration.id}
      rowClassName={(integration) => (integration.id === selectedId ? styles.selected : undefined)}
      onRowClick={(integration) => onView(integration.id)}
      isLoading={isLoading}
      loadingMessage="Loading integrations…"
      emptyMessage="No integrations yet. Add one to connect an MCP server."
      errorMessage={errorMessage}
      retryLabel="Try again"
      onRetry={onRetry}
    />
  );
}
