import { useMemo, useState } from "react";
import type { DataTableSort } from "../components/DataTable";

type Comparer<TRow> = (first: TRow, second: TRow) => number;

interface UseClientTableOptions<TRow> {
  /** Rows after searching and filtering. */
  rows: readonly TRow[];
  /** One comparer per sortable column id. */
  comparers: Readonly<Record<string, Comparer<TRow>>>;
  initialSort: DataTableSort;
  pageSize: number;
  /** Changes whenever the search or filters change, which returns the table to page 1. */
  resetKey: string;
}

/**
 * Sorting and paging for lists the backend returns whole (no server-side paging or sorting in the
 * contract). Safe because the full list is already in memory.
 */
export function useClientTable<TRow>({
  rows,
  comparers,
  initialSort,
  pageSize,
  resetKey,
}: UseClientTableOptions<TRow>) {
  const [sort, setSort] = useState(initialSort);
  const [pageState, setPageState] = useState({ resetKey, page: 1 });

  const sortedRows = useMemo(() => {
    const compare = comparers[sort.columnId];
    if (!compare) return [...rows];
    const directionFactor = sort.direction === "ascending" ? 1 : -1;
    return [...rows].sort((first, second) => compare(first, second) * directionFactor);
  }, [rows, comparers, sort]);

  const pageCount = Math.max(1, Math.ceil(sortedRows.length / pageSize));
  // A new search or filter starts again at page 1; a shrinking list never strands the user.
  const requestedPage = pageState.resetKey === resetKey ? pageState.page : 1;
  const page = Math.min(requestedPage, pageCount);

  return {
    sort,
    toggleSort: (columnId: string) =>
      setSort((current) => ({
        columnId,
        direction:
          current.columnId === columnId && current.direction === "ascending"
            ? "descending"
            : "ascending",
      })),
    page,
    setPage: (nextPage: number) => setPageState({ resetKey, page: nextPage }),
    pageSize,
    totalRows: sortedRows.length,
    pageRows: sortedRows.slice((page - 1) * pageSize, page * pageSize),
  };
}
