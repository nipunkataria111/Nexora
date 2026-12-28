import type { ReactNode } from "react";
import { joinClassNames } from "../../utils/joinClassNames";
import styles from "./DefinitionList.module.scss";

export interface DefinitionItem {
  term: string;
  description: ReactNode;
}

interface DefinitionListProps {
  items: readonly DefinitionItem[];
  columns?: 1 | 2 | 3;
  label?: string;
}

/** Label / value pairs (e.g. "Status: Active"), stacked or in two columns. */
export function DefinitionList({ items, columns = 1, label }: DefinitionListProps) {
  return (
    <dl
      aria-label={label}
      className={joinClassNames(
        styles.list,
        columns === 2 && styles.twoColumns,
        columns === 3 && styles.threeColumns,
      )}
    >
      {items.map((item) => (
        <div key={item.term} className={styles.item}>
          <dt className={styles.term}>{item.term}</dt>
          <dd className={styles.description}>{item.description}</dd>
        </div>
      ))}
    </dl>
  );
}
