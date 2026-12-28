import type { ReactNode } from "react";
import styles from "./ListToolbar.module.scss";

interface ListToolbarProps {
  label: string;
  /** Search and filters, on the left. */
  children: ReactNode;
  /** Primary actions, on the right. */
  actions?: ReactNode;
}

/** The search / filter / action row above each list. */
export function ListToolbar({ label, children, actions }: ListToolbarProps) {
  return (
    <div className={styles.toolbar} role="search" aria-label={label}>
      <div className={styles.controls}>{children}</div>
      {actions && <div className={styles.actions}>{actions}</div>}
    </div>
  );
}
