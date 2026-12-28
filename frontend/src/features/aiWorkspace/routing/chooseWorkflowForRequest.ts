import { reportError, toAppError, type AppError } from "../../../errors";
import type { AppDispatch, RootState } from "../../../store/store";
import {
  assistantReplied,
  routingStarted,
  selectLastWorkflow,
  workflowAutoSelected,
} from "../store/aiWorkspaceSlice";
import type { SubmitPayload } from "../types";
import {
  describeAutoSelection,
  describeNoMatchingWorkflow,
  NO_RUNNABLE_WORKFLOW_MESSAGE,
  ROUTING_FAILED_MESSAGE,
} from "./routingCopy";
import { requestWorkflowRouting } from "./workflowRoutingApi";

export interface ChosenWorkflow {
  id: string;
  name: string;
}

export interface RoutingContext {
  projectId: string;
  phaseId?: string;
  payload: SubmitPayload;
  signal: AbortSignal;
  /** False once the request was superseded (new chat, another request): nothing more is posted. */
  isCurrent: () => boolean;
}

/** A refusal explains itself; anything else is a failure to choose. */
function describeRoutingError(error: AppError): string {
  return error.code === "FORBIDDEN" || error.code === "VALIDATION_ERROR"
    ? error.message
    : ROUTING_FAILED_MESSAGE;
}

/**
 * The Auto step of a request: asks the platform which workflow fits and says so in the
 * conversation. Null when there is nothing to run; the conversation then already says why, and
 * Try again sends the same message with whatever is selected by then.
 */
export async function chooseWorkflowForRequest(
  dispatch: AppDispatch,
  getState: () => RootState,
  { projectId, phaseId, payload, signal, isCurrent }: RoutingContext,
): Promise<ChosenWorkflow | null> {
  const previous = selectLastWorkflow(getState());
  dispatch(routingStarted());
  try {
    const decision = await requestWorkflowRouting(
      projectId,
      {
        instruction: payload.text,
        attachmentNames: payload.attachments.map((attachment) => attachment.name),
        previousWorkflowId: previous?.projectId === projectId ? previous.workflowId : null,
        ...(phaseId ? { phaseId } : {}),
      },
      signal,
    );
    if (!isCurrent()) return null;
    if (decision.outcome !== "matched") {
      dispatch(
        assistantReplied({
          message:
            decision.outcome === "no_match"
              ? describeNoMatchingWorkflow(decision.reason)
              : NO_RUNNABLE_WORKFLOW_MESSAGE,
          tone: "default",
          retryPayload: payload,
        }),
      );
      return null;
    }
    dispatch(workflowAutoSelected(describeAutoSelection(decision.workflowName, decision.reason)));
    return { id: decision.workflowId, name: decision.workflowName };
  } catch (thrownError) {
    if (!isCurrent()) return null;
    const error = toAppError(thrownError);
    reportError(error, { action: "aiWorkspace/routeRequest" });
    dispatch(
      assistantReplied({
        message: describeRoutingError(error),
        tone: "error",
        retryPayload: payload,
      }),
    );
    return null;
  }
}
