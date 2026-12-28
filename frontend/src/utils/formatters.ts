const integerFormatter = new Intl.NumberFormat("en-US");

export function formatInteger(value: number): string {
  return integerFormatter.format(value);
}

export function getInitials(fullName: string): string {
  return fullName
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((namePart) => namePart[0]?.toUpperCase() ?? "")
    .join("");
}

const dateFormatter = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "2-digit",
  year: "numeric",
});
const timeFormatter = new Intl.DateTimeFormat("en-US", {
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});
const monthYearFormatter = new Intl.DateTimeFormat("en-US", { month: "short", year: "numeric" });

function parseTimestamp(isoTimestamp: string): Date | null {
  const timestamp = new Date(isoTimestamp);
  return Number.isNaN(timestamp.getTime()) ? null : timestamp;
}

/** "Oct 13, 2026 · 09:42" (the design's timestamp format); "—" for missing or invalid input. */
export function formatDateTime(isoTimestamp: string | null): string {
  const timestamp = isoTimestamp ? parseTimestamp(isoTimestamp) : null;
  if (!timestamp) return "—";
  return `${dateFormatter.format(timestamp)} · ${timeFormatter.format(timestamp)}`;
}

/** "Oct 08, 2026"; "—" for missing or invalid input. */
export function formatDate(isoTimestamp: string | null): string {
  const timestamp = isoTimestamp ? parseTimestamp(isoTimestamp) : null;
  return timestamp ? dateFormatter.format(timestamp) : "—";
}

/** "Oct 2026"; "—" for invalid input. */
export function formatMonthYear(isoTimestamp: string): string {
  const timestamp = parseTimestamp(isoTimestamp);
  return timestamp ? monthYearFormatter.format(timestamp) : "—";
}

/** "24s", "1m 48s", "3m 02s" — run durations as shown in the design. */
export function formatDuration(totalSeconds: number): string {
  const wholeSeconds = Math.max(0, Math.round(totalSeconds));
  const minutes = Math.floor(wholeSeconds / 60);
  const seconds = wholeSeconds % 60;
  if (minutes === 0) return `${seconds}s`;
  return `${minutes}m ${String(seconds).padStart(2, "0")}s`;
}

/** Shown wherever the backend doesn't provide a value yet. */
export const EMPTY_VALUE = "—";

/** Shown on fields and actions the backend can't support yet. */
export const NOT_AVAILABLE_YET = "Not available yet";
