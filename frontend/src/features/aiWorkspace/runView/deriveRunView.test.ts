import { describe, expect, it } from "vitest";
import type { JournalEntry } from "../types";
import { derivePendingRunView, deriveRunView, toDisplayId } from "./deriveRunView";
import { describeStepDuration, formatStepDuration } from "./runViewDisplay";
import type { PendingRun, RunDefinition, TrackedRun } from "./trackedRun";

const RUN_ID = "7f3a21b4-0000-4000-8000-000000000000";
const START = Date.parse("2026-11-04T10:00:00Z");

function secondsAfterStart(seconds: number): string {
  return new Date(START + seconds * 1000).toISOString();
}

function buildDefinition(stepCount: number): RunDefinition {
  return {
    steps: Array.from({ length: stepCount }, (_, stepIndex) => ({
      id: `step-${stepIndex + 1}`,
      label: `Step label ${stepIndex + 1}`,
      agentIds: [`agent-${stepIndex + 1}`],
      outputVariable: `output${stepIndex + 1}`,
    })),
    agents: Array.from({ length: stepCount }, (_, agentIndex) => ({
      id: `agent-${agentIndex + 1}`,
      name: `Agent ${agentIndex + 1}`,
      description: `Does thing ${agentIndex + 1}`,
    })),
  };
}

function stepCompleted(sequence: number, stepNumber: number, seconds: number): JournalEntry {
  return {
    sequence,
    type: "StepCompleted",
    timestamp: secondsAfterStart(seconds),
    data: {
      stepId: `step-${stepNumber}`,
      state: JSON.stringify({
        [`output${stepNumber}`]: `Result of step ${stepNumber}\nmore detail`,
      }),
    },
  };
}

function buildTrackedRun(overrides: Partial<TrackedRun> & { stepCount?: number } = {}): TrackedRun {
  const { stepCount = 3, ...trackedOverrides } = overrides;
  return {
    reference: { projectId: "project-1", runId: RUN_ID },
    workflowName: "Any workflow",
    definitionStatus: "loaded",
    definition: buildDefinition(stepCount),
    snapshot: { id: RUN_ID, status: "Running", currentStep: null, createdAt: secondsAfterStart(0) },
    journal: [],
    startedAtMs: START,
    sourceDocuments: [],
    cancel: "idle",
    decidedApprovalIds: [],
    answeredInputIds: [],
    ...trackedOverrides,
  };
}

describe("deriveRunView", () => {
  it.each([3, 6, 15])("renders every step of a %i-step workflow", (stepCount) => {
    const view = deriveRunView(buildTrackedRun({ stepCount }));

    expect(view.steps).toHaveLength(stepCount);
    expect(view.steps.map((step) => step.id)).toEqual(
      Array.from({ length: stepCount }, (_, stepIndex) => `step-${stepIndex + 1}`),
    );
  });

  it("shows completed steps with their durations and summaries, and the next step running", () => {
    const view = deriveRunView(
      buildTrackedRun({
        snapshot: { id: RUN_ID, status: "Running", currentStep: "step-3" },
        journal: [stepCompleted(1, 1, 48), stepCompleted(2, 2, 160)],
      }),
    );

    expect(view.phase).toBe("running");
    expect(view.steps.map((step) => step.status)).toEqual(["completed", "completed", "running"]);
    expect(view.steps[0]).toMatchObject({ durationMs: 48_000, summary: "Result of step 1" });
    expect(view.steps[1].durationMs).toBe(112_000);
    expect(view.steps[2].startedAtMs).toBe(START + 160_000);
    expect(view.completedCount).toBe(2);
    expect(view.currentStep?.id).toBe("step-3");
  });

  it("uses a step's own start event for its duration when the journal has one", () => {
    const view = deriveRunView(
      buildTrackedRun({
        stepCount: 2,
        snapshot: { id: RUN_ID, status: "Running", currentStep: "step-2" },
        journal: [
          {
            sequence: 1,
            type: "StepStarted",
            timestamp: secondsAfterStart(10),
            data: { stepId: "step-1" },
          },
          stepCompleted(2, 1, 40),
        ],
      }),
    );

    expect(view.steps[0].durationMs).toBe(30_000);
  });

  it("marks the step that needs a person's input", () => {
    const view = deriveRunView(
      buildTrackedRun({
        snapshot: { id: RUN_ID, status: "AwaitingApproval", currentStep: "step-2" },
        journal: [stepCompleted(1, 1, 48)],
      }),
    );

    expect(view.phase).toBe("needs_input");
    expect(view.steps.map((step) => step.status)).toEqual(["completed", "needs_input", "queued"]);
  });

  it("marks the failed step and keeps later steps queued", () => {
    const view = deriveRunView(
      buildTrackedRun({
        snapshot: { id: RUN_ID, status: "Failed", currentStep: "step-2" },
        journal: [stepCompleted(1, 1, 5)],
      }),
    );

    expect(view.phase).toBe("failed");
    expect(view.steps.map((step) => step.status)).toEqual(["completed", "failed", "queued"]);
  });

  it("shows the failed step retrying once the resumed run is working again", () => {
    const failedJournal: JournalEntry[] = [
      stepCompleted(1, 1, 5),
      { sequence: 2, type: "StepFailed", data: { stepId: "step-2", code: "provider.http.504" } },
    ];
    const accepted = deriveRunView(
      buildTrackedRun({
        snapshot: { id: RUN_ID, status: "Pending", currentStep: null },
        journal: failedJournal,
      }),
    );
    expect(accepted.steps.map((step) => step.status)).toEqual(["completed", "running", "queued"]);
    expect(accepted.steps[1].isRetrying).toBe(true);

    const resumed = deriveRunView(
      buildTrackedRun({
        snapshot: { id: RUN_ID, status: "Running", currentStep: "step-2" },
        journal: [
          ...failedJournal,
          { sequence: 3, type: "RunResumed", data: { stepId: "step-2" } },
          { sequence: 4, type: "StepStarted", data: { stepId: "step-2" } },
        ],
      }),
    );
    expect(resumed.steps.map((step) => step.status)).toEqual(["completed", "running", "queued"]);
    expect(resumed.steps[1].isRetrying).toBe(true);

    // Completed after the retry: the step reads as completed, not as retrying.
    const done = deriveRunView(
      buildTrackedRun({
        snapshot: { id: RUN_ID, status: "Running", currentStep: "step-3" },
        journal: [
          ...failedJournal,
          { sequence: 3, type: "RunResumed", data: { stepId: "step-2" } },
          stepCompleted(4, 2, 30),
        ],
      }),
    );
    expect(done.steps.map((step) => step.status)).toEqual(["completed", "completed", "running"]);
    expect(done.steps[1].isRetrying).toBeUndefined();
  });

  it("marks cancelled and interrupted runs at the step they stopped on", () => {
    const cancelled = deriveRunView(
      buildTrackedRun({ snapshot: { id: RUN_ID, status: "Cancelled", currentStep: "step-1" } }),
    );
    const interrupted = deriveRunView(
      buildTrackedRun({ snapshot: { id: RUN_ID, status: "Interrupted", currentStep: "step-1" } }),
    );

    expect(cancelled.steps[0].status).toBe("cancelled");
    expect(interrupted.steps[0].status).toBe("interrupted");
  });

  it("shows every step completed for a finished run whose journal does not describe steps", () => {
    const view = deriveRunView(
      buildTrackedRun({ snapshot: { id: RUN_ID, status: "Completed", currentStep: "done" } }),
    );

    // "done" is not a step of the workflow, so it is not shown as one.
    expect(view.phase).toBe("completed");
    expect(view.steps).toHaveLength(3);
    expect(view.steps.every((step) => step.status === "completed")).toBe(true);
  });

  it("treats the first waiting step as running when the backend names no current step", () => {
    const view = deriveRunView(buildTrackedRun({ journal: [stepCompleted(1, 1, 10)] }));

    expect(view.steps.map((step) => step.status)).toEqual(["completed", "running", "queued"]);
  });

  it("still lists the steps a run reports when its workflow definition could not be loaded", () => {
    const view = deriveRunView(
      buildTrackedRun({
        definition: null,
        definitionStatus: "failed",
        snapshot: { id: RUN_ID, status: "Running", currentStep: "step-b" },
        journal: [stepCompleted(1, 1, 3)],
      }),
    );

    expect(view.steps.map((step) => [step.label, step.status])).toEqual([
      ["step-1", "completed"],
      ["step-b", "running"],
    ]);
  });

  it("falls back to the agent id when an agent is unknown, and to no agents for non-agent steps", () => {
    const definition = buildDefinition(2);
    definition.steps[0].agentIds = ["agent-missing"];
    definition.steps[1].agentIds = [];
    const view = deriveRunView(buildTrackedRun({ definition }));

    expect(view.steps[0].agents).toEqual([
      { id: "agent-missing", name: "agent-missing", description: "" },
    ]);
    expect(view.steps[1].agents).toEqual([]);
  });

  it("reports a cancel in flight and an unknown status as still running", () => {
    expect(deriveRunView(buildTrackedRun({ cancel: "requested" })).isCancelling).toBe(true);
    expect(
      deriveRunView(
        buildTrackedRun({ snapshot: { id: RUN_ID, status: "Cancelling", currentStep: null } }),
      ).isCancelling,
    ).toBe(true);
    expect(
      deriveRunView(
        buildTrackedRun({ snapshot: { id: RUN_ID, status: "Mystery", currentStep: null } }),
      ).phase,
    ).toBe("running");
  });

  it("ends the run at the backend's last update", () => {
    const view = deriveRunView(
      buildTrackedRun({
        snapshot: {
          id: RUN_ID,
          status: "Completed",
          currentStep: null,
          createdAt: secondsAfterStart(0),
          updatedAt: secondsAfterStart(90),
        },
      }),
    );

    expect(view.endedAtMs).toBe(START + 90_000);
  });
});

describe("derivePendingRunView", () => {
  const pending: PendingRun = {
    workflowName: "Any workflow",
    definitionStatus: "loaded",
    definition: buildDefinition(3),
    sourceDocuments: ["brief.pdf"],
    startedAtMs: START,
  };

  it("shows every step of the workflow queued, each with its agent, before there is a run", () => {
    const view = derivePendingRunView(pending);

    expect(view.phase).toBe("starting");
    expect(view.displayId).toBe("");
    expect(view.sourceDocuments).toEqual(["brief.pdf"]);
    expect(view.steps.map((step) => [step.label, step.status, step.agents[0].name])).toEqual([
      ["Step label 1", "queued", "Agent 1"],
      ["Step label 2", "queued", "Agent 2"],
      ["Step label 3", "queued", "Agent 3"],
    ]);
    expect(view.completedCount).toBe(0);
    expect(view.currentStep).toBeNull();
  });

  it.each([
    ["loading", "loading"],
    ["failed", "unavailable"],
  ] as const)("reports steps as %s -> %s while the workflow is not read", (status, source) => {
    const view = derivePendingRunView({ ...pending, definitionStatus: status, definition: null });

    expect(view.stepsSource).toBe(source);
    expect(view.steps).toEqual([]);
  });
});

describe("run view helpers", () => {
  it("builds a short reference from the run id", () => {
    expect(toDisplayId(RUN_ID)).toBe("EX-7F3A21");
  });

  it("formats durations in whole seconds and minutes", () => {
    expect(formatStepDuration(48_000)).toBe("48s");
    expect(formatStepDuration(67_000)).toBe("1m 7s");
    expect(formatStepDuration(112_000)).toBe("1m 52s");
  });

  it("times a running step against the current time", () => {
    const view = deriveRunView(
      buildTrackedRun({ snapshot: { id: RUN_ID, status: "Running", currentStep: "step-1" } }),
    );

    expect(describeStepDuration(view.steps[0], START + 67_000)).toBe("1m 7s");
    expect(describeStepDuration(view.steps[0], null)).toBeNull();
  });
});
