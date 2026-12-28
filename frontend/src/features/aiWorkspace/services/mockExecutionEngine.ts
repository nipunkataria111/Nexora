import type {
  ApprovalRequest,
  RunEventListener,
  RunHandle,
  StartRunInput,
  WorkflowStepDefinition,
} from "../types";

/** Runs `task` after `delayMs` and returns a function that cancels it. */
export type Scheduler = (task: () => void, delayMs: number) => () => void;

/** The only place a real timer is created; tests inject a manual scheduler instead. */
export const timeoutScheduler: Scheduler = (task, delayMs) => {
  const timeoutHandle = setTimeout(task, delayMs);
  return () => clearTimeout(timeoutHandle);
};

/** Requests containing this phrase make the simulated run fail once, so recovery can be tried. */
const SIMULATED_FAILURE_PATTERN = /\bsimulate[d]?\s+(?:a\s+)?fail(?:ure|s)?\b/i;

export const SIMULATED_FAILURE_MESSAGE =
  "Simulated failure: this step was set to fail so you can try recovery. Retrying will succeed.";

export function shouldSimulateFailure(request: string): boolean {
  return SIMULATED_FAILURE_PATTERN.test(request);
}

/** A run continued after a change request re-executes its step; `revision` counts those. */
export interface MockRunInput extends StartRunInput {
  revision?: number;
}

export function buildApprovalRequest(
  step: WorkflowStepDefinition,
  revision: number,
): ApprovalRequest | null {
  if (!step.approval) return null;
  return {
    ...step.approval,
    summary:
      revision > 0
        ? `Revision ${revision}, updated from your feedback. ${step.approval.summary}`
        : step.approval.summary,
    revision,
  };
}

/** The step a simulated failure lands on: the middle one, but never a step awaiting approval. */
function findFailingStepIndex(input: MockRunInput): number {
  const { workflow, request, attempt, revision = 0 } = input;
  if (attempt !== 1 || revision > 0 || !shouldSimulateFailure(request)) return -1;

  let failingStepIndex = Math.floor(workflow.steps.length / 2);
  while (failingStepIndex > 0 && workflow.steps[failingStepIndex].approval) failingStepIndex -= 1;
  return failingStepIndex;
}

/**
 * Replays a workflow as a sequence of events with no network access. Each step starts
 * immediately after the previous one finishes and takes its `simulatedDurationMs`. A step with
 * an approval config pauses the run after it has worked: no further events are emitted until
 * the caller resolves the approval and starts a continuation from the next step.
 */
export function startMockRun(
  input: MockRunInput,
  onEvent: RunEventListener,
  scheduler: Scheduler,
): RunHandle {
  const { runId, workflow, fromStepIndex, revision = 0 } = input;
  const failingStepIndex = findFailingStepIndex(input);
  let cancelPendingTask: (() => void) | null = null;
  let isCancelled = false;

  function runStep(stepIndex: number) {
    if (isCancelled) return;
    const step = workflow.steps[stepIndex];
    if (!step) {
      onEvent({ type: "run_completed", runId });
      return;
    }

    onEvent({ type: "step_started", runId, stepId: step.id });
    cancelPendingTask = scheduler(() => {
      if (stepIndex === failingStepIndex) {
        onEvent({
          type: "step_failed",
          runId,
          stepId: step.id,
          errorMessage: SIMULATED_FAILURE_MESSAGE,
        });
        return;
      }

      const approvalRequest = buildApprovalRequest(
        step,
        stepIndex === fromStepIndex ? revision : 0,
      );
      if (approvalRequest) {
        onEvent({ type: "approval_requested", runId, stepId: step.id, request: approvalRequest });
        return;
      }

      onEvent({
        type: "step_completed",
        runId,
        stepId: step.id,
        durationSeconds: step.simulatedDurationMs / 1000,
        resultPreview: step.resultPreview,
      });
      runStep(stepIndex + 1);
    }, step.simulatedDurationMs);
  }

  runStep(fromStepIndex);

  return {
    cancel: () => {
      isCancelled = true;
      cancelPendingTask?.();
    },
  };
}
