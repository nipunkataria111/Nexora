import styles from "./HistorySkeleton.module.scss";

interface HistorySkeletonProps {
  /** Announced to screen readers, e.g. "Loading runs". */
  label: string;
  rows?: number;
}

/** Placeholder bars shown while a region loads; the region keeps its final shape. */
export function HistorySkeleton({ label, rows = 4 }: HistorySkeletonProps) {
  return (
    <div role="status" aria-label={label} className={styles.skeleton}>
      {Array.from({ length: rows }, (_, rowIndex) => (
        <span key={rowIndex} className={styles.bar} aria-hidden="true" />
      ))}
    </div>
  );
}
