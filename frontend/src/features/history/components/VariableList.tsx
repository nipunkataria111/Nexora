import type { JournalVariable } from "../types";
import { ValueBlock } from "./ValueBlock";
import styles from "./VariableList.module.scss";

interface VariableListProps {
  variables: readonly JournalVariable[];
  emptyMessage: string;
}

/** Workflow variables as name + value, each tagged with the step it came from when that is known. */
export function VariableList({ variables, emptyMessage }: VariableListProps) {
  if (variables.length === 0) {
    return emptyMessage ? <p className={styles.empty}>{emptyMessage}</p> : null;
  }

  return (
    <ul className={styles.list}>
      {variables.map((variable) => (
        <li key={variable.key} className={styles.item}>
          <div className={styles.heading}>
            <span className={styles.key}>{variable.label}</span>
            {variable.producedBy && (
              <span className={styles.source}>
                from step {variable.producedBy.position} · {variable.producedBy.name}
              </span>
            )}
          </div>
          <ValueBlock value={variable.value} />
        </li>
      ))}
    </ul>
  );
}
