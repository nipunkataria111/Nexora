import type { InputAnswer } from "../humanInput/runInputRequests";
import { apiRequest } from "../../../api/apiClient";
import { AppError } from "../../../errors";
import { asNumber, asString, isObject } from "../../../utils/guards";
import type { ArtifactSummary, RunSnapshot } from "../types";
import { notSupported } from "../../../api/backendLimits";
import { fetchHumanRequests } from "./runJournal";

export { fetchRunJournal } from "./runJournal";

/**
 * Workflow runs live inside a project (`/projects/{projectId}/runs`). A run is started with
 * `workflowId` and `instruction` and answered with 202 and the run in its first state; progress and
 * results are then read from the run and its events. A failed or interrupted run is continued with
 * `resume` (the same run, not a new one). The backend stores no run artifacts.
 */
function runsPath(projectId: string, runId?: string, subResource?: string): string {
  const collectionPath = `/projects/${encodeURIComponent(projectId)}/runs`;
  if (!runId) return collectionPath;
  const runPath = `${collectionPath}/${encodeURIComponent(runId)}`;
  return subResource ? `${runPath}/${subResource}` : runPath;
}

function invalidResponse(resourceName: string): AppError {
  return new AppError("UNKNOWN_ERROR", `Received an invalid ${resourceName} from the server.`);
}

/** The backend's statuses (`awaiting_approval`) as the screens name them (`AwaitingApproval`). */
export function toRunStatus(status: string): string {
  if (status === "queued") return "Pending";
  return status
    .split("_")
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join("");
}

/** Only these can be continued from their last checkpoint. */
export function canResumeStatus(status: string): boolean {
  return status === "failed" || status === "interrupted";
}

/** A run reply → snapshot. A run without an id or a status cannot be followed, so it is rejected. */
export function normalizeRun(payload: unknown): RunSnapshot {
  if (!isObject(payload)) throw invalidResponse("run");
  const id = asString(payload.id);
  const status = asString(payload.status);
  if (!id || !status) throw invalidResponse("run");
  const createdAt = asString(payload.createdAt);
  const updatedAt = asString(payload.finishedAt) || asString(payload.startedAt);
  const failureCode = asString(payload.failureCode);
  const workflowVersion = asNumber(payload.workflowVersion, 0);
  return {
    id,
    status: toRunStatus(status),
    currentStep: asString(payload.currentStep) || null,
    ...(createdAt ? { createdAt } : {}),
    ...(updatedAt ? { updatedAt } : {}),
    canResume: canResumeStatus(status),
    ...(failureCode ? { failureCode } : {}),
    ...(workflowVersion > 0 ? { workflowVersion } : {}),
  };
}

export interface StartRunRequest {
  projectId: string;
  workflowId: string;
  instruction: string;
}

/** Starts a run. Never retried: a repeated POST would start a second run. */
export async function startRun(
  request: StartRunRequest,
  signal?: AbortSignal,
): Promise<RunSnapshot> {
  return normalizeRun(
    await apiRequest(runsPath(request.projectId), {
      method: "POST",
      body: {
        workflowId: request.workflowId,
        instruction: request.instruction,
      },
      signal,
    }),
  );
}

/**
 * The run's current state, or null when the server answered without a body (an "accepted" reply
 * that has nothing to report yet), which callers treat as "keep waiting". The backend reports every
 * wait for a person as `awaiting_approval`, so when only questions are open the run is shown as
 * awaiting input.
 */
export async function fetchRun(
  projectId: string,
  runId: string,
  signal?: AbortSignal,
): Promise<RunSnapshot | null> {
  const payload = await apiRequest(runsPath(projectId, runId), { signal });
  if (payload === null) return null;
  const snapshot = normalizeRun(payload);
  if (snapshot.status !== "AwaitingApproval") return snapshot;
  const open = (await fetchHumanRequests(projectId, runId, signal)).filter(
    (request) => request.status === "pending",
  );
  const onlyQuestions = open.length > 0 && open.every((request) => request.kind === "input");
  return onlyQuestions ? { ...snapshot, status: "AwaitingInput" } : snapshot;
}

/**
 * Continues a failed or interrupted run from its last checkpoint (`POST …/resume`, 202). Refusals
 * are 409 with the reason (no checkpoint, not resumable, a tool call whose outcome is unknown).
 * Never retried. The reply only says the run is queued, so there is no snapshot to return.
 */
export async function resumeRun(
  projectId: string,
  runId: string,
  signal?: AbortSignal,
): Promise<RunSnapshot | null> {
  await apiRequest(runsPath(projectId, runId, "resume"), { method: "POST", body: {}, signal });
  return null;
}

/**
 * Asks the backend to cancel a run. A resolved call means the request was accepted; the run's own
 * status then reports it. Never retried: it is a state change.
 */
export async function cancelRun(
  projectId: string,
  runId: string,
  signal?: AbortSignal,
): Promise<void> {
  await apiRequest(runsPath(projectId, runId, "cancel"), { method: "POST", signal });
}

/**
 * Records a reviewer's decision on a tool call the run paused for. The run continues once every
 * open request has been decided. With `approveAllForRun`, the backend also approves the run's other
 * waiting tool calls and every later one; destructive tools and questions still wait for a person.
 * Resolves to the requests the backend reports as approved with this decision (none otherwise).
 * Never retried: it is a decision.
 */
export async function decideRunApproval(
  projectId: string,
  runId: string,
  approvalId: string,
  decision: { approved: boolean; comment: string; approveAllForRun?: boolean },
  signal?: AbortSignal,
): Promise<string[]> {
  const comment = decision.comment.trim();
  const reply = await apiRequest(
    runsPath(projectId, runId, `approvals/${encodeURIComponent(approvalId)}`),
    {
      method: "POST",
      body: {
        decision: decision.approved ? "approve" : "reject",
        reason: comment || null,
        ...(decision.approved && decision.approveAllForRun ? { approveAllForRun: true } : {}),
      },
      signal,
    },
  );
  const approved = isObject(reply) ? reply.approvedRequestIds : undefined;
  return Array.isArray(approved) ? approved.map((id) => asString(id)).filter(Boolean) : [];
}

/** Answers an open question: the picked options and the text (null when there is none). Never retried: it is an answer. */
export async function answerRunInput(
  projectId: string,
  runId: string,
  inputId: string,
  answer: InputAnswer,
  signal?: AbortSignal,
): Promise<void> {
  await apiRequest(runsPath(projectId, runId, `inputs/${encodeURIComponent(inputId)}`), {
    method: "POST",
    body: { selectedOptions: answer.selectedOptions, response: answer.response.trim() || null },
    signal,
  });
}

/** The backend keeps no run artifacts: a run's result is its output, read from its events. */
/**
 * The model-written account of a finished run: `pending` while it is being written, `succeeded` with its text, `failed` when it
 * could not be written (the run itself is unaffected) and `none` for a run that has no summary (it ended before summaries existed).
 */
export type RunSummaryStatus = "pending" | "succeeded" | "failed" | "none";

export interface RunSummary {
  status: RunSummaryStatus;
  text: string | null;
}

export function normalizeRunSummary(payload: unknown): RunSummary {
  if (!isObject(payload)) throw invalidResponse("run summary");
  const status = asString(payload.status);
  if (status !== "pending" && status !== "succeeded" && status !== "failed" && status !== "none") {
    throw invalidResponse("run summary");
  }
  const text = asString(payload.summary).trim();
  // A summary without text is not one: it is shown as unavailable, never as an empty message.
  if (status === "succeeded" && !text) return { status: "failed", text: null };
  return { status, text: status === "succeeded" ? text : null };
}

/** The summary of a run (`GET …/runs/{id}/summary`). It is read separately from the run so a slow model never slows the run's screen. */
export async function fetchRunSummary(
  projectId: string,
  runId: string,
  signal?: AbortSignal,
): Promise<RunSummary> {
  return normalizeRunSummary(await apiRequest(runsPath(projectId, runId, "summary"), { signal }));
}

export const fetchRunArtifacts: (
  projectId: string,
  runId: string,
  signal?: AbortSignal,
) => Promise<ArtifactSummary[]> = async () => [];

export const downloadRunArtifact: (
  projectId: string,
  runId: string,
  artifactId: string,
  signal?: AbortSignal,
) => Promise<Blob> = async () => {
  throw notSupported("Downloading run files");
};
