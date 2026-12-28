import { AppError } from "../../../errors";
import { MOCK_WORKFLOWS } from "../mock/mockWorkflows";
import {
  WORKFLOW_INTENTS,
  type InterpretRequestInput,
  type RequestInterpretation,
  type ResolveApprovalInput,
  type RunEventListener,
  type RunHandle,
  type StartRunInput,
  type WorkflowDefinition,
} from "../types";
import { ruleBasedIntentClassifier, type IntentClassifier } from "./intentClassifier";
import { startMockRun, timeoutScheduler, type Scheduler } from "./mockExecutionEngine";
import { resolveWorkflowForIntents } from "./workflowResolver";

/**
 * Everything the AI Workspace needs from the platform. The UI depends only on this contract;
 * a real implementation backed by the AI orchestration API replaces the mock one below.
 */
export interface AiWorkspaceService {
  /** Decides which workflow (and so which agents and steps) fulfils a user's request. */
  interpretRequest: (input: InterpretRequestInput) => Promise<RequestInterpretation>;
  /**
   * Starts a run and reports progress through `onEvent` until it completes, fails, pauses for
   * approval or is cancelled. Failures are reported as events, not thrown.
   */
  startRun: (input: StartRunInput, onEvent: RunEventListener) => RunHandle;
  /**
   * Records a person's decision on a step that is awaiting approval and reports the events that
   * follow (the step completing, failing or being redone, and the run continuing).
   * Throws a NOT_FOUND `AppError` when the run or step is unknown.
   */
  resolveApproval: (input: ResolveApprovalInput, onEvent: RunEventListener) => RunHandle;
}

/** Simulated "thinking" time so the interpreting state is visible. */
const MOCK_INTERPRETATION_DELAY_MS = 600;

export const REJECTED_STEP_MESSAGE =
  "You rejected this step. Retry to run it again, or start a new chat.";

interface MockServiceOptions {
  catalog?: readonly WorkflowDefinition[];
  classifier?: IntentClassifier;
  scheduler?: Scheduler;
}

function describeSelection(workflow: WorkflowDefinition): string {
  const stepCount = workflow.steps.length;
  const agentCount = workflow.agents.length;
  const selection =
    workflow.intents.length > 1
      ? `I split your request into ${workflow.intents.length} tasks and combined them into one workflow, "${workflow.name}"`
      : `I matched your request to the "${workflow.name}" workflow`;
  return `${selection}: ${stepCount} steps across ${agentCount} agents. Starting a simulated run now.`;
}

/** Attachments are classified by file name so a file alone, like "PRD_v2.pdf", is enough. */
function buildClassifierText({ request, attachments }: InterpretRequestInput): string {
  const fileNames = attachments.map((attachment) => attachment.name.replace(/[_.-]+/g, " "));
  return [request, ...fileNames].join(" ").trim();
}

/** In-memory implementation for the frontend prototype. Makes no network calls. */
export function createMockAiWorkspaceService({
  catalog = MOCK_WORKFLOWS,
  classifier = ruleBasedIntentClassifier,
  scheduler = timeoutScheduler,
}: MockServiceOptions = {}): AiWorkspaceService {
  // A real backend remembers its runs; the mock keeps what it needs to continue one.
  const startedRuns = new Map<string, StartRunInput>();
  const revisionsByRunStep = new Map<string, number>();

  function waitFor(delayMs: number): Promise<void> {
    return new Promise((resolve) => {
      scheduler(resolve, delayMs);
    });
  }

  function trackRun(onEvent: RunEventListener, runId: string): RunEventListener {
    return (event) => {
      if (event.type === "run_completed" || event.type === "step_failed") {
        // Failed runs stay resumable through startRun, which records them again.
        startedRuns.delete(runId);
      }
      onEvent(event);
    };
  }

  const service: AiWorkspaceService = {
    async interpretRequest(input) {
      await waitFor(MOCK_INTERPRETATION_DELAY_MS);
      const { intents, confidence } = await classifier.classify(buildClassifierText(input));
      const workflow = confidence ? resolveWorkflowForIntents(intents, catalog) : null;

      if (!workflow || !confidence) {
        return {
          status: "needs_clarification",
          message:
            "I couldn't tell which task you'd like to run. Pick one below, or describe it using the name of a document or deliverable, such as the PRD or test cases.",
          suggestedIntents: [...WORKFLOW_INTENTS],
        };
      }
      return {
        status: "matched",
        workflow,
        confidence,
        rationale: describeSelection(workflow),
      };
    },

    startRun(input, onEvent) {
      startedRuns.set(input.runId, input);
      return startMockRun(input, trackRun(onEvent, input.runId), scheduler);
    },

    resolveApproval(input, onEvent) {
      const startedRun = startedRuns.get(input.runId);
      const stepIndex = startedRun?.workflow.steps.findIndex((step) => step.id === input.stepId);
      if (!startedRun || stepIndex === undefined || stepIndex === -1) {
        throw new AppError("NOT_FOUND", "This run is no longer available.");
      }
      const step = startedRun.workflow.steps[stepIndex];
      const trackedListener = trackRun(onEvent, input.runId);

      if (input.decision === "reject") {
        trackedListener({
          type: "step_failed",
          runId: input.runId,
          stepId: step.id,
          errorMessage: REJECTED_STEP_MESSAGE,
        });
        return { cancel: () => undefined };
      }

      if (input.decision === "request_changes") {
        const revisionKey = `${input.runId}:${step.id}`;
        const revision = (revisionsByRunStep.get(revisionKey) ?? 0) + 1;
        revisionsByRunStep.set(revisionKey, revision);
        return startMockRun(
          { ...startedRun, fromStepIndex: stepIndex, revision },
          trackedListener,
          scheduler,
        );
      }

      trackedListener({
        type: "step_completed",
        runId: input.runId,
        stepId: step.id,
        durationSeconds: step.simulatedDurationMs / 1000,
        resultPreview: step.resultPreview,
      });
      return startMockRun(
        { ...startedRun, fromStepIndex: stepIndex + 1 },
        trackedListener,
        scheduler,
      );
    },
  };
  return service;
}

/**
 * The single place the app chooses its service. Swap this for the API-backed implementation
 * once the backend exists; nothing else changes.
 */
export const aiWorkspaceService: AiWorkspaceService = createMockAiWorkspaceService();
