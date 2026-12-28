import { Link } from "react-router";
import { DataTable, type DataTableColumn } from "../../../components/DataTable";
import { buildAgentDetailPath } from "../agentRoutes";
import type { AgentSummary } from "../types";
import { AgentSkillsSummary } from "./AgentSkillsSummary";
import { AgentStatusBadge } from "./AgentStatusBadge";
import styles from "./AgentsTable.module.scss";

interface AgentsTableProps {
  agents: readonly AgentSummary[];
  isLoading: boolean;
  errorMessage: string | null;
  emptyMessage: string;
  onRetry: () => void;
}

// The agent name link is stretched over its row, so the whole row opens the agent.
const COLUMNS: DataTableColumn<AgentSummary>[] = [
  {
    id: "agent",
    header: "Agent",
    className: styles.agentColumn,
    renderCell: (agent) => (
      <div className={styles.agentCell}>
        <Link to={buildAgentDetailPath(agent.id)} className={styles.agentName}>
          {agent.name}
        </Link>
        {agent.description && (
          <span className={styles.agentDescription} title={agent.description}>
            {agent.description}
          </span>
        )}
      </div>
    ),
  },
  {
    id: "model",
    header: "LLM Model",
    className: styles.modelColumn,
    renderCell: (agent) => agent.modelName || "—",
  },
  {
    id: "skill",
    header: "Skill",
    className: styles.skillColumn,
    renderCell: (agent) => <AgentSkillsSummary skills={agent.skills} />,
  },
  {
    id: "status",
    header: "Status",
    className: styles.statusColumn,
    renderCell: (agent) => <AgentStatusBadge status={agent.status} />,
  },
];

export function AgentsTable({
  agents,
  isLoading,
  errorMessage,
  emptyMessage,
  onRetry,
}: AgentsTableProps) {
  return (
    <DataTable
      caption="Agents"
      columns={COLUMNS}
      rows={agents}
      getRowKey={(agent) => agent.id}
      rowClassName={styles.linkedRow}
      isLoading={isLoading}
      loadingMessage="Loading agents…"
      emptyMessage={emptyMessage}
      errorMessage={errorMessage}
      retryLabel="Try again"
      onRetry={onRetry}
    />
  );
}
