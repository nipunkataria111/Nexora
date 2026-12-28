import { Link } from "react-router";
import { StatusMessage } from "../../../components/StatusMessage";
import { EMPTY_VALUE } from "../../../utils/formatters";
import { buildSkillDetailPath } from "../skillRoutes";
import { SkillStatusBadge } from "./SkillStatusBadge";
import styles from "./SkillCards.module.scss";
import type { SkillListProps } from "./SkillsTable";

/** Card grid view (Figma 40:11698). The name link is stretched over each card. */
export function SkillCards({
  skills,
  isLoading,
  errorMessage,
  emptyMessage,
  onRetry,
}: SkillListProps) {
  if (isLoading && skills.length === 0) {
    return (
      <div className={styles.status}>
        <StatusMessage tone="loading" message="Loading skills…" />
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
  if (skills.length === 0) return <p className={styles.status}>{emptyMessage}</p>;

  return (
    <ul className={styles.grid} aria-label="Skills">
      {skills.map((skill) => {
        return (
          <li key={skill.id} className={styles.card}>
            <div className={styles.cardHeader}>
              <Link to={buildSkillDetailPath(skill.id)} className={styles.name}>
                {skill.name}
              </Link>
              <SkillStatusBadge status={skill.status} />
            </div>
            <p className={styles.description}>{skill.description}</p>
            <p className={styles.updated}>{`Version ${skill.version || EMPTY_VALUE}`}</p>
          </li>
        );
      })}
    </ul>
  );
}
