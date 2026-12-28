import { Link } from "react-router";
import { StatusMessage } from "../../../components/StatusMessage";
import { buildAgentDetailPath } from "../agentRoutes";
import type { AgentSummary } from "../types";
import { AgentSkillsSummary } from "./AgentSkillsSummary";
import { AgentStatusBadge } from "./AgentStatusBadge";
import styles from "./AgentCards.module.scss";
import { EMPTY_VALUE } from "../../../utils/formatters";

interface AgentCardsProps {
  agents: readonly AgentSummary[];
  isLoading: boolean;
  errorMessage: string | null;
  emptyMessage: string;
  onRetry: () => void;
}

/**
 * Card grid alternative to the table (not in the design — built from the same tokens).
 * The name link is stretched over the card, so the whole card opens the agent.
 */
export function AgentCards({
  agents,
  isLoading,
  errorMessage,
  emptyMessage,
  onRetry,
}: AgentCardsProps) {
  if (isLoading && agents.length === 0) {
    return (
      <div className={styles.status}>
        <StatusMessage tone="loading" message="Loading agents…" />
      </div>
    );
  }
  if (errorMessage) {
    return (
      <div className={styles.status}>
        <StatusMessage
          tone="error"
          message={errorMessage}
          retryLabel="Try again"
          onRetry={onRetry}
        />
      </div>
    );
  }
  if (agents.length === 0) return <p className={styles.status}>{emptyMessage}</p>;

  return (
    <ul className={styles.grid} aria-label="Agents">
      {agents.map((agent) => {
        return (
          <li key={agent.id} className={styles.card}>
            <div className={styles.cardHeader}>
              <Link to={buildAgentDetailPath(agent.id)} className={styles.name}>
                {agent.name}
              </Link>
              <AgentStatusBadge status={agent.status} />
            </div>
            <p className={styles.description}>{agent.description || EMPTY_VALUE}</p>
            <dl className={styles.meta}>
              <div className={styles.metaItem}>
                <dt className={styles.metaTerm}>LLM model</dt>
                <dd className={styles.metaValue}>{agent.modelName || "—"}</dd>
              </div>
              <div className={styles.metaItem}>
                <dt className={styles.metaTerm}>Skill</dt>
                <dd className={styles.metaValue}>
                  <AgentSkillsSummary skills={agent.skills} />
                </dd>
              </div>
            </dl>
          </li>
        );
      })}
    </ul>
  );
}
