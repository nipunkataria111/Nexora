import type { BadgeTone } from "../../components/Badge";
import type { ActionId } from "../../authorization";
import type { UserStatusChangeKind } from "./types";

/** The backend's `UserApprovalStatus` names, compared case-insensitively. */
const STATUS = {
  pending: "pendingapproval",
  approved: "approved",
  rejected: "rejected",
  disabled: "disabled",
} as const;

const normalize = (status: string) => status.trim().toLowerCase();

export function isApprovedStatus(status: string): boolean {
  return normalize(status) === STATUS.approved;
}

/** "PendingApproval" → "Pending approval". Values it doesn't know are shown as the backend sent them. */
export function formatStatusLabel(status: string): string {
  const spaced = status.trim().replace(/([a-z])([A-Z])/g, "$1 $2");
  return spaced ? spaced.charAt(0).toUpperCase() + spaced.slice(1).toLowerCase() : "";
}

/** Only an explicit "Approved" is a positive state; anything else needs an administrator's eye. */
export function getStatusTone(status: string): BadgeTone {
  switch (normalize(status)) {
    case STATUS.approved:
      return "success";
    case STATUS.rejected:
      return "danger";
    case STATUS.disabled:
      return "neutral";
    default:
      return "warning";
  }
}

/**
 * What an administrator can do to an account in each state. A status this build doesn't know
 * offers nothing, rather than guessing which action is safe.
 */
export function getAvailableStatusChanges(status: string): UserStatusChangeKind[] {
  switch (normalize(status)) {
    case STATUS.pending:
      return ["approve", "reject"];
    case STATUS.rejected:
      return ["approve"];
    case STATUS.approved:
      return ["disable"];
    case STATUS.disabled:
      return ["enable"];
    default:
      return [];
  }
}

/** The registry action each change is gated by. Whether THIS user may be changed by the caller comes from the row's `allowedActions`. */
export const STATUS_CHANGE_ACTION: Record<UserStatusChangeKind, ActionId> = {
  approve: "user.approve",
  reject: "user.reject",
  disable: "user.disable",
  enable: "user.enable",
};

/** Changes that take access away, so they ask for confirmation and an optional reason. */
export function isRestrictiveChange(kind: UserStatusChangeKind): kind is "reject" | "disable" {
  return kind === "reject" || kind === "disable";
}
