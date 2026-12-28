import { describe, expect, it } from "vitest";
import { createManualScheduler } from "../../../test/manualScheduler";
import { MOCK_WORKFLOWS } from "../mock/mockWorkflows";
import type { RunEvent, StartRunInput, WorkflowDefinition } from "../types";
import {
  buildApprovalRequest,
  shouldSimulateFailure,
  startMockRun,
  type MockRunInput,
} from "./mockExecutionEngine";

function findWorkflow(workflowId: string): WorkflowDefinition {
  const workflow = MOCK_WORKFLOWS.find((candidate) => candidate.id === workflowId);
  if (!workflow) throw new Error(`Missing mock workflow: ${workflowId}`);
  return workflow;
}

// No step needs approval, so a run goes straight through.
const generateTestCases = findWorkflow("workflow-generate-test-cases");
// "Validate requirements" (index 4) needs approval; the middle step (index 3) does not.
const analyzePrd = findWorkflow("workflow-analyze-prd");
const approvalStepIndex = analyzePrd.steps.findIndex((step) => step.approval);

function buildInput(overrides: Partial<MockRunInput> = {}): MockRunInput {
  const input: StartRunInput = {
    runId: "run-1",
    workflow: generateTestCases,
    request: "Generate test cases",
    fromStepIndex: 0,
    attempt: 1,
  };
  return { ...input, ...overrides };
}

function startRecordedRun(input: MockRunInput) {
  const manualScheduler = createManualScheduler();
  const events: RunEvent[] = [];
  const handle = startMockRun(input, (event) => events.push(event), manualScheduler.scheduler);
  return { manualScheduler, events, handle };
}

const eventTypes = (events: readonly RunEvent[]) => events.map((event) => event.type);

describe("startMockRun", () => {
  it("starts the first step immediately and advances one step per scheduled task", () => {
    const { manualScheduler, events } = startRecordedRun(buildInput());

    expect(eventTypes(events)).toEqual(["step_started"]);
    expect(events[0]).toMatchObject({ stepId: generateTestCases.steps[0].id });

    manualScheduler.runNext();
    expect(eventTypes(events)).toEqual(["step_started", "step_completed", "step_started"]);
    expect(events[2]).toMatchObject({ stepId: generateTestCases.steps[1].id });
  });

  it("completes every step in order and then the run when nothing needs approval", () => {
    const { manualScheduler, events } = startRecordedRun(buildInput());
    manualScheduler.runAll();

    const completedStepIds = events.flatMap((event) =>
      event.type === "step_completed" ? [event.stepId] : [],
    );
    expect(completedStepIds).toEqual(generateTestCases.steps.map((step) => step.id));
    expect(events[events.length - 1]).toEqual({ type: "run_completed", runId: "run-1" });
  });

  it("waits each step's simulated duration and reports it with its result", () => {
    const { manualScheduler, events } = startRecordedRun(buildInput());
    const [firstStep] = generateTestCases.steps;

    expect(manualScheduler.runNext()).toBe(firstStep.simulatedDurationMs);
    expect(events[1]).toEqual({
      type: "step_completed",
      runId: "run-1",
      stepId: firstStep.id,
      durationSeconds: firstStep.simulatedDurationMs / 1000,
      resultPreview: firstStep.resultPreview,
    });
  });

  it("produces identical events for identical input", () => {
    const firstRun = startRecordedRun(buildInput());
    const secondRun = startRecordedRun(buildInput());
    firstRun.manualScheduler.runAll();
    secondRun.manualScheduler.runAll();

    expect(firstRun.events).toEqual(secondRun.events);
  });

  it("stops emitting events once cancelled", () => {
    const { manualScheduler, events, handle } = startRecordedRun(buildInput());
    handle.cancel();
    manualScheduler.runAll();

    expect(events).toHaveLength(1);
  });
});

describe("approval steps", () => {
  const prdInput = (overrides: Partial<MockRunInput> = {}) =>
    buildInput({ workflow: analyzePrd, request: "Analyze the PRD", ...overrides });

  it("pauses after an approval step does its work and emits nothing further", () => {
    const { manualScheduler, events } = startRecordedRun(prdInput());
    manualScheduler.runAll();

    const lastEvent = events[events.length - 1];
    expect(lastEvent).toMatchObject({
      type: "approval_requested",
      stepId: analyzePrd.steps[approvalStepIndex].id,
    });
    expect(lastEvent.type === "approval_requested" && lastEvent.request).toMatchObject({
      revision: 0,
      decisions: ["approve", "request_changes"],
    });
    expect(events.some((event) => event.type === "run_completed")).toBe(false);
    expect(
      events.filter((event) => event.type === "step_completed").map((event) => event.stepId),
    ).toEqual(analyzePrd.steps.slice(0, approvalStepIndex).map((step) => step.id));
    expect(manualScheduler.pendingCount()).toBe(0);
  });

  it("continues from the step after the approval and completes the run", () => {
    const { manualScheduler, events } = startRecordedRun(
      prdInput({ fromStepIndex: approvalStepIndex + 1 }),
    );
    manualScheduler.runAll();

    expect(events[0]).toMatchObject({
      type: "step_started",
      stepId: analyzePrd.steps[approvalStepIndex + 1].id,
    });
    expect(events[events.length - 1].type).toBe("run_completed");
  });

  it("re-runs the step and asks again with a higher revision after a change request", () => {
    const { manualScheduler, events } = startRecordedRun(
      prdInput({ fromStepIndex: approvalStepIndex, revision: 1 }),
    );
    manualScheduler.runAll();

    const lastEvent = events[events.length - 1];
    expect(lastEvent.type === "approval_requested" && lastEvent.request.revision).toBe(1);
    expect(lastEvent.type === "approval_requested" && lastEvent.request.summary).toMatch(
      /^Revision 1/,
    );
  });
});

describe("simulated failure", () => {
  it("fails the middle step once when the request asks for it", () => {
    const failingRequest = "Generate test cases and simulate failure";
    const { manualScheduler, events } = startRecordedRun(buildInput({ request: failingRequest }));
    manualScheduler.runAll();

    const failedStep = generateTestCases.steps[Math.floor(generateTestCases.steps.length / 2)];
    expect(events[events.length - 1]).toMatchObject({ type: "step_failed", stepId: failedStep.id });
    expect(events.some((event) => event.type === "run_completed")).toBe(false);
    expect(manualScheduler.pendingCount()).toBe(0);
  });

  it("resumes from the failed step on retry and then succeeds", () => {
    const failedStepIndex = Math.floor(generateTestCases.steps.length / 2);
    const { manualScheduler, events } = startRecordedRun(
      buildInput({
        request: "Generate test cases and simulate failure",
        fromStepIndex: failedStepIndex,
        attempt: 2,
      }),
    );
    manualScheduler.runAll();

    expect(events[0]).toMatchObject({
      type: "step_started",
      stepId: generateTestCases.steps[failedStepIndex].id,
    });
    expect(events.some((event) => event.type === "step_failed")).toBe(false);
    expect(events[events.length - 1].type).toBe("run_completed");
  });

  it("never lands on a step that is waiting for approval", () => {
    const workflow: WorkflowDefinition = {
      ...analyzePrd,
      // Make the middle step (index 3) an approval step; the failure moves to an earlier one.
      steps: analyzePrd.steps.map((step, stepIndex) =>
        stepIndex === 3
          ? { ...step, approval: analyzePrd.steps[approvalStepIndex].approval }
          : step,
      ),
    };
    const { manualScheduler, events } = startRecordedRun(
      buildInput({ workflow, request: "simulate failure" }),
    );
    manualScheduler.runAll();

    expect(events[events.length - 1]).toMatchObject({
      type: "step_failed",
      stepId: workflow.steps[2].id,
    });
  });
});

describe("buildApprovalRequest", () => {
  it("returns null for a step without approval", () => {
    expect(buildApprovalRequest(generateTestCases.steps[0], 0)).toBeNull();
  });
});

describe("shouldSimulateFailure", () => {
  it.each(["simulate failure", "Please SIMULATE A FAILURE here", "simulated failure"])(
    "recognises %j",
    (request) => {
      expect(shouldSimulateFailure(request)).toBe(true);
    },
  );

  it("ignores ordinary requests", () => {
    expect(shouldSimulateFailure("Analyze the PRD for failure modes")).toBe(false);
  });
});
