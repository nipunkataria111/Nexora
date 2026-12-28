import type { BadgeTone } from "../../components/Badge";
import { formatDuration } from "../../utils/formatters";
import type { JournalStepStatus } from "./types";

export interface StatusDisplay {
  label: string;
  tone: BadgeTone;
}

/** The backend's `RunStatus` names, compared without case or separators ("AwaitingApproval"). */
const RUN_STATUS_DISPLAY: Record<string, StatusDisplay> = {
  completed: { label: "Completed", tone: "success" },
  failed: { label: "Failed", tone: "danger" },
  running: { label: "Running", tone: "info" },
  pending: { label: "Pending", tone: "info" },
  awaitingapproval: { label: "Awaiting approval", tone: "warning" },
  awaitinginput: { label: "Awaiting input", tone: "warning" },
  cancelling: { label: "Cancelling", tone: "warning" },
  cancelled: { label: "Cancelled", tone: "neutral" },
  interrupted: { label: "Interrupted", tone: "warning" },
};

/** Runs that can still add journal events, so their journal is re-read until they end. */
const ACTIVE_RUN_STATUSES = new Set([
  "pending",
  "running",
  "awaitingapproval",
  "awaitinginput",
  "cancelling",
]);

function normalizeStatus(status: string): string {
  return status.toLowerCase().replace(/[\s_-]/g, "");
}

/** Unknown statuses are shown as the backend wrote them, never hidden or guessed. */
export function getRunStatusDisplay(status: string): StatusDisplay {
  return (
    RUN_STATUS_DISPLAY[normalizeStatus(status)] ?? {
      label: status.trim() || "Unknown",
      tone: "neutral",
    }
  );
}

export function isActiveRunStatus(status: string): boolean {
  return ACTIVE_RUN_STATUSES.has(normalizeStatus(status));
}

/** Runs that stopped part-way (not finished, not cancelled): where "why can't it resume?" matters. */
export function isStoppedRunStatus(status: string): boolean {
  const normalized = normalizeStatus(status);
  return normalized === "failed" || normalized === "interrupted";
}

export const STEP_STATUS_DISPLAY: Record<JournalStepStatus, StatusDisplay> = {
  completed: { label: "Completed", tone: "success" },
  failed: { label: "Failed", tone: "danger" },
  running: { label: "Running", tone: "info" },
  skipped: { label: "Skipped", tone: "neutral" },
  incomplete: { label: "Not finished", tone: "warning" },
};

export const WORKFLOW_STATUS_BADGES: Record<"active" | "inactive", StatusDisplay> = {
  active: { label: "Active", tone: "success" },
  inactive: { label: "Inactive", tone: "neutral" },
};

/** "240ms", "3.2s", "1m 48s"; the dash for an unknown duration. */
export function formatElapsed(totalSeconds: number | null): string {
  if (totalSeconds === null) return "—";
  if (totalSeconds < 1) return `${Math.round(totalSeconds * 1000)}ms`;
  if (totalSeconds < 60) return `${totalSeconds.toFixed(1)}s`;
  return formatDuration(totalSeconds);
}

const clockFormatter = new Intl.DateTimeFormat("en-US", {
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
});

/** "09:42:07": journal timestamps need seconds to order events; the dash for a missing one. */
export function formatClockTime(isoTimestamp: string | null): string {
  const timestamp = isoTimestamp ? new Date(isoTimestamp) : null;
  return timestamp && !Number.isNaN(timestamp.getTime()) ? clockFormatter.format(timestamp) : "—";
}
