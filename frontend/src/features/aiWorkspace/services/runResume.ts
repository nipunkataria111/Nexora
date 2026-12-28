import { AppError } from "../../../errors";
import { asString, isObject } from "../../../utils/guards";
import { fetchRun } from "../api/runsApi";
import type { RunReference } from "../types";
import { isStarterOnlyRefusal } from "./accountRuns";

/**
 * What resuming a run means to a person. Whether a run may be resumed is decided by the backend
 * (`RunResponse.canResume`); this module only words its answer, for the chat and for History.
 */

/** The backend's `resumeReason` codes, in words. A code not listed here gets `GENERIC_REASON`. */
const RESUME_REASON_TEXT: Readonly<Record<string, string>> = {
  "run.active": "The run is still working.",
  "run.completed": "The run already finished, so there is nothing to resume.",
  "run.cancelled": "The run was cancelled.",
  "run.checkpoint_unavailable": "The run stopped before it saved a point to continue from.",
  "run.configuration_unavailable":
    "The project's configuration can't be read right now, so the run can't be checked.",
  "run.configuration_changed": "The project's configuration changed after this run started.",
  "run.failure_not_retryable": "This kind of failure can't be continued.",
  "run.side_effect_indeterminate":
    "The step that stopped had already used a tool, so running it again could repeat what it did.",
  "run.resume_check_required": "The run's state could not be checked for resuming.",
};

const GENERIC_REASON = "The platform doesn't allow this run to be resumed.";

export const RESUME_FORBIDDEN_MESSAGE =
  "You don't have permission to resume runs in this project. Ask an admin to check your run access.";
export const RESUME_STARTER_ONLY_MESSAGE =
  "Only the person who started this run can resume it: the run uses their own connected accounts.";
export const RESUME_ALREADY_RUNNING_MESSAGE = "This run is already running.";
export const RESUME_NOT_FOUND_MESSAGE = "This run is no longer available.";
export const RESUME_FAILED_MESSAGE = "The run could not be resumed. Please try again.";
/** The AI Workspace follows one run at a time, so a run resumed from History waits its turn. */
export const RESUME_WORKSPACE_BUSY_MESSAGE =
  "The AI Workspace is still working on another run. Resume this one when it has finished.";

/** Why a run can't be resumed, from the backend's `resumeReason`; never the raw code. */
export function describeResumeReason(reason: string | undefined): string {
  return (reason && RESUME_REASON_TEXT[reason]) || GENERIC_REASON;
}

/** What to tell the person about a run the backend will not resume. */
export function describeNotResumable(reason: string | undefined): string {
  return `It can't be resumed: ${describeResumeReason(reason)}`;
}

export type ResumeFailureKind =
  /** 403: the backend refused the person's access. Resuming stays possible for someone who has it. */
  | "forbidden"
  /** 409 `run.not_resumable`: the backend checked the run and refuses it. */
  | "not_resumable"
  /** 409 `run.already_running`: someone (or another tab) resumed it already. */
  | "already_running"
  /** 404: the run does not exist (any more). */
  | "not_found"
  /** Anything else (network, server, unexpected): the run is as it was, and can be tried again. */
  | "other";

export interface ResumeFailure {
  kind: ResumeFailureKind;
  /** Written for the person: never a raw backend message. */
  message: string;
}

function readProblemCode(error: AppError): string {
  return isObject(error.cause) ? asString(error.cause.problemCode) : "";
}

export function classifyResumeError(error: AppError): ResumeFailureKind {
  const problemCode = readProblemCode(error);
  if (problemCode === "run.already_running") return "already_running";
  if (problemCode === "run.not_resumable") return "not_resumable";
  if (problemCode === "run.not_found" || error.code === "NOT_FOUND") return "not_found";
  if (error.code === "FORBIDDEN") return "forbidden";
  return "other";
}

/**
 * Words a failed resume request. A refusal for a run that cannot be resumed re-reads the run for the
 * backend's current reason (the refusal itself only says "not resumable"); if that read fails, the
 * reason is simply left general.
 */
export async function describeResumeFailure(
  error: AppError,
  run: RunReference,
  signal?: AbortSignal,
): Promise<ResumeFailure> {
  const kind = classifyResumeError(error);
  switch (kind) {
    case "forbidden":
      return {
        kind,
        message: isStarterOnlyRefusal(error)
          ? RESUME_STARTER_ONLY_MESSAGE
          : RESUME_FORBIDDEN_MESSAGE,
      };
    case "already_running":
      return { kind, message: RESUME_ALREADY_RUNNING_MESSAGE };
    case "not_found":
      return { kind, message: RESUME_NOT_FOUND_MESSAGE };
    case "not_resumable": {
      let reason: string | undefined;
      try {
        reason = (await fetchRun(run.projectId, run.runId, signal))?.resumeReason;
      } catch {
        reason = undefined;
      }
      return { kind, message: describeNotResumable(reason) };
    }
    default:
      // Connection and server errors already carry a message written for people; a validation
      // message is the backend's own wording and is not shown.
      return {
        kind,
        message:
          error.code === "NETWORK_ERROR" || error.code === "SERVER_ERROR"
            ? error.message
            : RESUME_FAILED_MESSAGE,
      };
  }
}
