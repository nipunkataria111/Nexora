import { DataTable, type DataTableColumn } from "../../../components/DataTable";
import { IconButton } from "../../../components/IconButton";
import { describeConfiguration } from "../llmConfigurationLabels";
import { ConnectionStatusBadge } from "./ConnectionStatusBadge";
import type { LlmConfigurationSummary } from "../types";
import styles from "./LlmConfigurationTable.module.scss";

interface LlmConfigurationTableProps {
  configurations: readonly LlmConfigurationSummary[];
  isLoading: boolean;
  errorMessage: string | null;
  onRetry: () => void;
  onView: (configurationId: string) => void;
  onEdit: (configurationId: string) => void;
  onDelete: (configurationId: string) => void;
}

export function LlmConfigurationTable({
  configurations,
  isLoading,
  errorMessage,
  onRetry,
  onView,
  onEdit,
  onDelete,
}: LlmConfigurationTableProps) {
  const columns: DataTableColumn<LlmConfigurationSummary>[] = [
    {
      id: "provider",
      header: "Provider",
      renderCell: (configuration) => configuration.provider,
    },
    {
      id: "status",
      header: "Status",
      renderCell: (configuration) => {
        return <ConnectionStatusBadge status={configuration.status} />;
      },
    },
    {
      id: "actions",
      header: "Actions",
      align: "end",
      renderCell: (configuration) => {
        const configurationName = describeConfiguration(configuration);
        return (
          <div className={styles.actions}>
            <IconButton
              icon="eye"
              label={`View ${configurationName}`}
              onClick={() => onView(configuration.id)}
            />
            <IconButton
              icon="pencil"
              label={`Edit ${configurationName}`}
              onClick={() => onEdit(configuration.id)}
            />
            <IconButton
              icon="trash"
              label={`Delete ${configurationName}`}
              onClick={() => onDelete(configuration.id)}
            />
          </div>
        );
      },
    },
  ];

  return (
    <DataTable
      caption="LLM configurations"
      columns={columns}
      rows={configurations}
      getRowKey={(configuration) => configuration.id}
      isLoading={isLoading}
      loadingMessage="Loading LLM configurations…"
      emptyMessage="No LLM configurations yet. Add one to make a model available to agents."
      errorMessage={errorMessage}
      retryLabel="Try again"
      onRetry={onRetry}
    />
  );
}
