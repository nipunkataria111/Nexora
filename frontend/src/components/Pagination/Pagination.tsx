import { Button } from "../Button";
import { formatInteger } from "../../utils/formatters";
import styles from "./Pagination.module.scss";

interface PaginationProps {
  /** Names what is being paged, for the landmark and the summary, e.g. "users". */
  itemLabel: string;
  page: number;
  pageSize: number;
  totalItems: number;
  onPageChange: (page: number) => void;
}

/** Previous / next paging with a "Showing 1–10 of 42 users" summary. Hidden when one page is enough. */
export function Pagination({
  itemLabel,
  page,
  pageSize,
  totalItems,
  onPageChange,
}: PaginationProps) {
  const pageCount = Math.max(1, Math.ceil(totalItems / pageSize));
  if (totalItems <= pageSize) return null;

  const firstItem = (page - 1) * pageSize + 1;
  const lastItem = Math.min(page * pageSize, totalItems);

  return (
    <nav className={styles.pagination} aria-label={`${itemLabel} pages`}>
      <p className={styles.summary} role="status">
        {`Showing ${formatInteger(firstItem)}–${formatInteger(lastItem)} of ${formatInteger(totalItems)} ${itemLabel}`}
      </p>
      <div className={styles.controls}>
        <Button size="sm" disabled={page <= 1} onClick={() => onPageChange(page - 1)}>
          Previous
        </Button>
        <span className={styles.position}>{`Page ${page} of ${pageCount}`}</span>
        <Button size="sm" disabled={page >= pageCount} onClick={() => onPageChange(page + 1)}>
          Next
        </Button>
      </div>
    </nav>
  );
}
