import { apiRequest } from "../../../api/apiClient";
import { AppError } from "../../../errors";
import { asString, isObject } from "../../../utils/guards";

/**
 * Auto mode (`POST /projects/{projectId}/workflow-routing`): the backend says which of the
 * project's workflows fits a request. It only chooses; the run is started like any other.
 */

/** The choice is made by a model, which on a self-hosted server can take minutes to load. */
const ROUTING_TIMEOUT_MS = 5 * 60_000;

export type RoutingDecision =
  | { outcome: "matched"; workflowId: string; workflowName: string; reason: string }
  | { outcome: "no_match" | "no_workflows"; reason: string };

export interface RoutingRequest {
  instruction: string;
  attachmentNames: readonly string[];
  /** The workflow that handled the previous message, so a follow-up can stay with it. */
  previousWorkflowId: string | null;
  /** Choose only among this project phase's workflows. */
  phaseId?: string;
}

export function normalizeRoutingDecision(payload: unknown): RoutingDecision {
  const record = isObject(payload) ? payload : {};
  const outcome = asString(record.outcome);
  const reason = asString(record.reason);
  if (outcome === "no_match" || outcome === "no_workflows") return { outcome, reason };
  const workflowId = asString(record.workflowId);
  if (outcome !== "matched" || !workflowId) {
    throw new AppError("UNKNOWN_ERROR", "Received an invalid workflow choice from the server.");
  }
  return { outcome, workflowId, workflowName: asString(record.workflowName), reason };
}

export async function requestWorkflowRouting(
  projectId: string,
  { instruction, attachmentNames, previousWorkflowId, phaseId }: RoutingRequest,
  signal?: AbortSignal,
): Promise<RoutingDecision> {
  return normalizeRoutingDecision(
    await apiRequest(`/projects/${encodeURIComponent(projectId)}/workflow-routing`, {
      method: "POST",
      body: {
        instruction,
        attachmentNames,
        ...(previousWorkflowId ? { previousWorkflowId } : {}),
        ...(phaseId ? { phaseId } : {}),
      },
      signal,
      timeoutMs: ROUTING_TIMEOUT_MS,
    }),
  );
}
