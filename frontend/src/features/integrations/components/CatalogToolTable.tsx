import { Badge } from "../../../components/Badge";
import { Button } from "../../../components/Button";
import { DataTable, type DataTableColumn } from "../../../components/DataTable";
import { describeEffect, describeUnusable, TOOL_STATUS_BADGES } from "../integrationLabels";
import type { CatalogTool } from "../types";
import styles from "./CatalogToolTable.module.scss";

interface CatalogToolTableProps {
  tools: readonly CatalogTool[];
  isLoading: boolean;
  errorMessage: string | null;
  emptyMessage: string;
  canManage: boolean;
  /** The tool an (de)activation is running for; "" when none is. */
  busyToolId: string;
  onRetry: () => void;
  onReview: (catalogToolId: string) => void;
  onSetActive: (catalogToolId: string, isActive: boolean) => void;
}

function needsDecision(tool: CatalogTool): boolean {
  return tool.status === "pending_review" || tool.status === "changed";
}

export function CatalogToolTable({
  tools,
  isLoading,
  errorMessage,
  emptyMessage,
  canManage,
  busyToolId,
  onRetry,
  onReview,
  onSetActive,
}: CatalogToolTableProps) {
  const columns: DataTableColumn<CatalogTool>[] = [
    {
      id: "tool",
      header: "Tool",
      renderCell: (tool) => (
        <div className={styles.stack}>
          <strong>{tool.remoteName}</strong>
          {tool.toolName && (
            <span className={styles.detail}>Used by agents as {tool.toolName}</span>
          )}
          {tool.rejectionReason && <span className={styles.detail}>{tool.rejectionReason}</span>}
        </div>
      ),
    },
    {
      id: "status",
      header: "Status",
      renderCell: (tool) => {
        const badge = TOOL_STATUS_BADGES[tool.status];
        return (
          <div className={styles.stack}>
            <Badge tone={badge.tone}>{badge.label}</Badge>
            {tool.unavailableReason && (
              <span className={styles.detail}>{describeUnusable(tool.unavailableReason)}</span>
            )}
          </div>
        );
      },
    },
    {
      id: "policy",
      header: "Policy",
      renderCell: (tool) =>
        tool.policy ? (
          <div className={styles.badges}>
            <Badge tone="info">{describeEffect(tool.policy.effect)}</Badge>
            <Badge tone={tool.policy.requiresApproval ? "warning" : "neutral"}>
              {tool.policy.requiresApproval ? "Needs approval" : "No approval"}
            </Badge>
          </div>
        ) : (
          <span className={styles.detail}>Not decided</span>
        ),
    },
    { id: "agents", header: "Agents", renderCell: (tool) => tool.assignedAgents },
    {
      id: "actions",
      header: "Actions",
      align: "end",
      renderCell: (tool) => (
        <div className={styles.actions}>
          {tool.current && !tool.rejectionReason && tool.status !== "unavailable" && (
            <Button
              size="sm"
              variant={needsDecision(tool) ? "primary" : "secondary"}
              disabled={!canManage}
              aria-label={`${needsDecision(tool) ? "Review" : "View"} ${tool.remoteName}`}
              onClick={() => onReview(tool.id)}
            >
              {needsDecision(tool) ? "Review" : "View"}
            </Button>
          )}
          {(tool.status === "inactive" || tool.status === "active") && (
            <Button
              size="sm"
              disabled={!canManage || busyToolId !== ""}
              isLoading={busyToolId === tool.id}
              aria-label={`${tool.status === "active" ? "Deactivate" : "Activate"} ${tool.remoteName}`}
              onClick={() => onSetActive(tool.id, tool.status !== "active")}
            >
              {tool.status === "active" ? "Deactivate" : "Activate"}
            </Button>
          )}
        </div>
      ),
    },
  ];

  return (
    <DataTable
      caption="Integration tools"
      columns={columns}
      rows={tools}
      getRowKey={(tool) => tool.id}
      isLoading={isLoading}
      loadingMessage="Loading tools…"
      emptyMessage={emptyMessage}
      errorMessage={errorMessage}
      retryLabel="Try again"
      onRetry={onRetry}
      isEmbedded
    />
  );
}
