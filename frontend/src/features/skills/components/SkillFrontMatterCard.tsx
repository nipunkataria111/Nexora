import type { FrontMatterEntry } from "../markdown/skillMarkdown";
import styles from "./SkillFrontMatterCard.module.scss";

interface SkillFrontMatterCardProps {
  entries: readonly FrontMatterEntry[];
}

export function SkillFrontMatterCard({ entries }: SkillFrontMatterCardProps) {
  return (
    <div className={styles.card}>
      <p className={styles.label}>Skill metadata (front matter)</p>
      {entries.length === 0 ? (
        <p className={styles.empty}>No front matter found.</p>
      ) : (
        <dl className={styles.entries}>
          {entries.map((entry) => (
            <div key={entry.key} className={styles.entry}>
              <dt className={styles.key}>{entry.key}</dt>
              <dd className={styles.value}>{entry.value}</dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}
