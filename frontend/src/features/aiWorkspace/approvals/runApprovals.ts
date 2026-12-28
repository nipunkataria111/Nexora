import { readEndedRequestIds } from "../humanInput/endedAttemptRequests";
import type { JournalEntry } from "../types";

/**
 * A tool call the backend paused for a person to approve (run status `AwaitingApproval`). The
 * journal records the request as `ApprovalRequested` (data: approvalId, agentId, toolName,
 * arguments, status "Pending") and the decision as `ApprovalDecided` (status "Approved" or
 * "Rejected"). The tool has not run yet.
 */
export interface PendingApproval {
  approvalId: string;
  agentId: string;
  /** The workflow step the agent is performing, when the request names it. */
  stepId: string;
  toolName: string;
  /** The proposed arguments, pretty-printed when they are JSON; "" when none were given. */
  arguments: string;
  /** Set when the call acts with the account of whoever started the run and the viewer is someone else. */
  isStarterOnly?: boolean;
}

export interface RunApprovalState {
  /** Requests waiting for a decision, oldest first (agents running in parallel may each ask). */
  pending: PendingApproval[];
  /** A request of this run has been decided: a wait after it is the backend resuming the agent. */
  hasDecided: boolean;
}

export const NO_APPROVALS: RunApprovalState = { pending: [], hasDecided: false };

export interface ToolCallDecision {
  approved: boolean;
  /** The reviewer's note, passed to the agent with a rejection. */
  comment: string;
  /**
   * Approve this request, every other one waiting in the run, and every later tool call of the
   * run: the backend approves those itself (`ApprovalAutoApproved`) until the run ends.
   * Questions (`ask_human`) and destructive tools still wait for a person.
   */
  approveAllForRun: boolean;
}

function isRequest(entry: JournalEntry): boolean {
  return /approval.*request/i.test(entry.type);
}

/** `ApprovalDecided`, or `ApprovalAutoApproved` once the run's tool calls are all approved. */
function isDecision(entry: JournalEntry): boolean {
  return /approval.*(decid|auto)/i.test(entry.type);
}

/** JSON (also JSON sent as a JSON string) shown indented; anything else as it came. */
export function formatToolArguments(rawArguments: string | undefined): string {
  let value: unknown = rawArguments?.trim() ?? "";
  for (let pass = 0; pass < 2 && typeof value === "string" && value; pass += 1) {
    try {
      value = JSON.parse(value);
    } catch {
      break;
    }
  }
  if (typeof value === "string") return value;
  return JSON.stringify(value, null, 2);
}

/**
 * The run's approval requests as its journal records them. A request counts as decided once the
 * journal records its decision, or once this browser has submitted one (`decidedApprovalIds`),
 * so the request is not offered again while the backend catches up. A request the backend still
 * waits on after an "approve all" (a destructive tool) is offered like any other.
 */
export function readRunApprovals(
  journal: readonly JournalEntry[],
  decidedApprovalIds: readonly string[] = [],
): RunApprovalState {
  const decided = new Set(decidedApprovalIds);
  const requests: PendingApproval[] = [];
  for (const entry of journal) {
    const approvalId = entry.data.approvalId;
    if (!approvalId) continue;
    if (isDecision(entry)) {
      decided.add(approvalId);
    } else if (isRequest(entry)) {
      requests.push({
        approvalId,
        agentId: entry.data.agentId ?? "",
        stepId: entry.data.stepId ?? "",
        toolName: entry.data.toolName ?? "",
        arguments: formatToolArguments(entry.data.arguments),
        ...(entry.data.starterOnly === "true" ? { isStarterOnly: true } : {}),
      });
    }
  }
  const ended = readEndedRequestIds(journal, "approvalId");
  return {
    pending: requests.filter(
      (request) => !decided.has(request.approvalId) && !ended.has(request.approvalId),
    ),
    hasDecided: requests.some((request) => decided.has(request.approvalId)),
  };
}
