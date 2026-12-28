import type { MouseEvent, ReactNode } from "react";
import { joinClassNames } from "../../utils/joinClassNames";
import { Icon } from "../Icon";
import { StatusMessage } from "../StatusMessage";
import styles from "./DataTable.module.scss";

const INTERACTIVE_SELECTOR = "a, button, input, select, textarea, label, [role='button']";

export type DataTableAlignment = "start" | "center" | "end";

export type DataTableSortDirection = "ascending" | "descending";

export interface DataTableSort {
  columnId: string;
  direction: DataTableSortDirection;
}

export interface DataTableColumn<TRow> {
  id: string;
  header: string;
  align?: DataTableAlignment;
  /** Feature-provided class for both header and body cells (e.g. column width). */
  className?: string;
  /** Makes the header a button that calls `onSortChange` (the caller sorts the rows). */
  isSortable?: boolean;
  renderCell: (row: TRow) => ReactNode;
}

interface DataTableProps<TRow> {
  caption: string;
  columns: readonly DataTableColumn<TRow>[];
  rows: readonly TRow[];
  getRowKey: (row: TRow) => string;
  /**
   * Extra class for each body row (e.g. to make the whole row a link target). A function chooses
   * it per row, e.g. to highlight the selected one.
   */
  rowClassName?: string | ((row: TRow) => string | undefined);
  /**
   * Makes the whole body row clickable. Clicks that land on a link, button or form control inside
   * the row are left to that control.
   */
  onRowClick?: (row: TRow) => void;
  isLoading: boolean;
  loadingMessage: string;
  emptyMessage: string;
  errorMessage?: string | null;
  retryLabel?: string;
  onRetry?: () => void;
  /** Drops the card chrome when the table sits inside another card. */
  isEmbedded?: boolean;
  /** The active sort, marked on its header for assistive technology. */
  sort?: DataTableSort;
  onSortChange?: (columnId: string) => void;
}

export function DataTable<TRow>({
  caption,
  columns,
  rows,
  getRowKey,
  rowClassName,
  onRowClick,
  isLoading,
  loadingMessage,
  emptyMessage,
  errorMessage,
  retryLabel,
  onRetry,
  isEmbedded = false,
  sort,
  onSortChange,
}: DataTableProps<TRow>) {
  function renderStatusRow(content: ReactNode) {
    return (
      <tr>
        <td colSpan={columns.length} className={styles.statusCell}>
          {content}
        </td>
      </tr>
    );
  }

  function renderBody() {
    if (isLoading && rows.length === 0) {
      return renderStatusRow(<StatusMessage tone="loading" message={loadingMessage} />);
    }
    if (errorMessage) {
      return renderStatusRow(
        <StatusMessage
          tone="error"
          message={errorMessage}
          retryLabel={retryLabel}
          onRetry={onRetry}
        />,
      );
    }
    if (rows.length === 0) return renderStatusRow(emptyMessage);

    function handleRowClick(row: TRow, event: MouseEvent<HTMLTableRowElement>) {
      const target = event.target as Element;
      if (target.closest(INTERACTIVE_SELECTOR)) return;
      onRowClick?.(row);
    }

    return rows.map((row) => (
      <tr
        key={getRowKey(row)}
        onClick={onRowClick ? (event) => handleRowClick(row, event) : undefined}
        className={joinClassNames(
          styles.row,
          typeof rowClassName === "function" ? rowClassName(row) : rowClassName,
        )}
      >
        {columns.map((column) => (
          <td
            key={column.id}
            className={joinClassNames(
              styles.cell,
              styles[`align-${column.align ?? "start"}`],
              column.className,
            )}
          >
            {column.renderCell(row)}
          </td>
        ))}
      </tr>
    ));
  }

  return (
    <div className={joinClassNames(styles.card, isEmbedded && styles.embedded)}>
      <table className={styles.table} aria-busy={isLoading || undefined}>
        <caption className={styles.caption}>{caption}</caption>
        <thead>
          <tr>
            {columns.map((column) => (
              <th
                key={column.id}
                scope="col"
                aria-sort={
                  sort?.columnId === column.id
                    ? sort.direction
                    : column.isSortable
                      ? "none"
                      : undefined
                }
                className={joinClassNames(
                  styles.headerCell,
                  styles[`align-${column.align ?? "start"}`],
                  column.className,
                )}
              >
                {column.isSortable && onSortChange ? (
                  <button
                    type="button"
                    className={styles.sortButton}
                    onClick={() => onSortChange(column.id)}
                  >
                    {column.header}
                    <Icon
                      name="select-chevron"
                      size="xs"
                      className={joinClassNames(
                        styles.sortIcon,
                        sort?.columnId === column.id && styles.sortIconActive,
                        sort?.columnId === column.id &&
                          sort.direction === "ascending" &&
                          styles.sortIconAscending,
                      )}
                    />
                  </button>
                ) : (
                  column.header
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{renderBody()}</tbody>
      </table>
    </div>
  );
}
