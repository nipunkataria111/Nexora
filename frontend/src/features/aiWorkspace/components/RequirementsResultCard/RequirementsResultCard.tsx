import { Icon } from "../../../../components/Icon";
import { joinClassNames } from "../../../../utils/joinClassNames";
import type { RequirementRecord, RequirementsResult } from "../../results/requirementsResult";
import styles from "./RequirementsResultCard.module.scss";

interface RequirementsResultCardProps {
  result: RequirementsResult;
  onEditRequirement: (requirement: RequirementRecord) => void;
  onDownloadCsv: () => void;
  onViewHistory: () => void;
}

/** Priorities that call for attention are red; everything else is neutral. */
function isUrgentPriority(priority: string): boolean {
  return /^(high|critical|urgent)$/i.test(priority);
}

/** A structured result as a table of records with an edit action each, and the actions that follow. */
export function RequirementsResultCard({
  result,
  onEditRequirement,
  onDownloadCsv,
  onViewHistory,
}: RequirementsResultCardProps) {
  return (
    <div className={styles.wrapper}>
      <section className={styles.card} aria-label={result.title}>
        <header className={styles.header}>
          <h3 className={styles.title}>{result.title}</h3>
          <p className={styles.summary}>{result.summary}</p>
        </header>
        <ul className={styles.rows}>
          {result.requirements.map((requirement) => (
            <li key={requirement.id} className={styles.row}>
              <span className={styles.id}>{requirement.id}</span>
              <span className={styles.text}>{requirement.text}</span>
              <span className={styles.chips}>
                {requirement.priority && (
                  <span
                    className={joinClassNames(
                      styles.chip,
                      isUrgentPriority(requirement.priority) ? styles.urgent : styles.neutral,
                    )}
                  >
                    {requirement.priority}
                  </span>
                )}
                {requirement.flags.map((flag) => (
                  <span key={flag} className={joinClassNames(styles.chip, styles.flag)}>
                    {flag}
                  </span>
                ))}
              </span>
              <button
                type="button"
                className={styles.edit}
                aria-label={`Edit ${requirement.id}`}
                onClick={() => onEditRequirement(requirement)}
              >
                <Icon name="edit" size="md" />
              </button>
            </li>
          ))}
        </ul>
      </section>
      <div className={styles.actions}>
        <button
          type="button"
          className={joinClassNames(styles.action, styles.outline)}
          onClick={onDownloadCsv}
        >
          <Icon name="download" size="md" />
          Download CSV
        </button>
        <button
          type="button"
          className={joinClassNames(styles.action, styles.plain)}
          onClick={onViewHistory}
        >
          <Icon name="arrow-forward" size="md" />
          View in History
        </button>
      </div>
    </div>
  );
}
