import { describe, expect, it } from "vitest";
import { NO_APPROVALS } from "../approvals/runApprovals";
import { NO_INPUT_REQUESTS } from "../humanInput/runInputRequests";
import { readActivityEvent, type ActivityEvent } from "../liveActivity/runActivity";
import type { RunView, RunViewStep } from "../runView/runViewTypes";
import type { ConversationMessage } from "../types";
import { buildThread } from "./buildThread";

function buildStep(
  stepNumber: number,
  status: RunViewStep["status"],
  agentName: string | null = `Agent ${stepNumber}`,
): RunViewStep {
  return {
    id: `step-${stepNumber}`,
    label: `Step ${stepNumber}`,
    agents: agentName ? [{ id: `a-${stepNumber}`, name: agentName, description: "" }] : [],
    status,
    durationMs: null,
    startedAtMs: null,
    summary: null,
  };
}

function buildView(statuses: RunViewStep["status"][], phase: RunView["phase"]): RunView {
  const steps = statuses.map((status, stepIndex) => buildStep(stepIndex + 1, status));
  return {
    runId: "run-1",
    displayId: "EX-RUN1",
    workflowName: "Any workflow",
    phase,
    isCancelling: false,
    sourceDocuments: ["brief.pdf"],
    stepsSource: "loaded",
    startedAtMs: null,
    endedAtMs: null,
    steps,
    completedCount: statuses.filter((status) => status === "completed").length,
    currentStep:
      steps.find((step) => step.status !== "queued" && step.status !== "completed") ?? null,
    approvals: NO_APPROVALS,
    inputs: NO_INPUT_REQUESTS,
  };
}

function stepEvent(eventId: string, sequence: number): ActivityEvent {
  const event = readActivityEvent({
    eventId,
    eventType: "StepCompleted",
    runId: "run-1",
    sequence,
    occurredAt: "2026-01-01T10:00:00Z",
    data: { stepId: "step-1", agentId: "a-1", agentName: "Agent 1" },
  });
  if (!event) throw new Error("the test event is not readable");
  return event;
}

const USER_MESSAGE: ConversationMessage = {
  id: "message-1",
  kind: "user",
  text: "Do the thing",
  attachments: [],
};
const ACTIVITY: ConversationMessage = { id: "message-2", kind: "run_activity", runId: "run-1" };

function threadFor(view: RunView, messages: ConversationMessage[] = [USER_MESSAGE, ACTIVITY]) {
  return buildThread({
    messages,
    runViewsById: { "run-1": view },
    activeRunId: "run-1",
  });
}

describe("buildThread", () => {
  it("puts the run's card right under the message that started it, and nothing step-by-step after it", () => {
    const items = threadFor(buildView(["completed", "completed", "running", "queued"], "running"));

    expect(items.map((item) => item.kind)).toEqual(["user", "execution"]);
    expect(items[1]).toMatchObject({
      kind: "execution",
      id: "run-1-execution",
      request: "Do the thing",
    });
  });

  it("keeps the card for a run that has not been accepted yet, after the latest message", () => {
    const items = buildThread({
      messages: [USER_MESSAGE],
      runViewsById: {},
      activeRunId: null,
      pendingRunView: { ...buildView(["queued"], "starting"), runId: "" },
    });

    expect(items.map((item) => item.kind)).toEqual(["user", "execution"]);
    expect(items[1]).toMatchObject({ id: "pending-execution" });
  });

  it("gives the card the live activity while the run executes, and the kept activity once it is over", () => {
    const event = stepEvent("e1", 1);
    const kept = stepEvent("e2", 2);
    const outcome: ConversationMessage = {
      id: "message-3",
      kind: "assistant",
      text: "Done.",
      tone: "default",
      suggestedIntents: [],
      retryPayload: null,
      isWorkflowOutput: true,
      activity: [kept],
    };
    const view = buildView(["completed"], "completed");

    const live = buildThread({
      messages: [USER_MESSAGE, ACTIVITY],
      runViewsById: { "run-1": view },
      activeRunId: "run-1",
      liveActivity: { events: [event], responses: [], note: null },
    });
    const finished = buildThread({
      messages: [USER_MESSAGE, ACTIVITY, outcome],
      runViewsById: { "run-1": view },
      activeRunId: null,
    });

    expect(live.find((item) => item.kind === "execution")).toMatchObject({ events: [event] });
    expect(finished.find((item) => item.kind === "execution")).toMatchObject({ events: [kept] });
  });

  it("says a waiting run is waiting for a person until its request has been read", () => {
    const items = threadFor(buildView(["completed", "needs_input", "queued"], "needs_input"));

    expect(items.some((item) => item.kind === "input_request")).toBe(false);
    expect(items.at(-1)).toMatchObject({
      kind: "agent",
      card: {
        label: "Agent 2",
        needsInput: true,
        paragraphs: [
          "Agent 2 is waiting for a person before it can continue.",
          "What it needs shows here as soon as the platform reports it.",
        ],
      },
    });
    expect(items.some((item) => item.kind === "working")).toBe(false);
  });

  it("asks each question an agent asked, with its context, under the agent's name", () => {
    const items = threadFor({
      ...buildView(["completed", "needs_input"], "needs_input"),
      inputs: {
        pending: [
          {
            inputId: "i-1",
            agentId: "a-1",
            stepId: "",
            question: "Which region?\nBe specific.",
            context: "Missing from the brief: the region.",
            options: ["North", "South"],
            allowsMultiple: false,
            maxSelections: null,
            allowsText: true,
          },
        ],
        hasAnswered: false,
      },
    });

    expect(items.find((item) => item.kind === "input_request")).toMatchObject({
      inputId: "i-1",
      card: {
        label: "Agent 1",
        needsInput: true,
        paragraphs: ["Which region?", "Be specific."],
        note: "Missing from the brief: the region.",
      },
      form: { options: ["North", "South"], allowsMultiple: false, maxSelections: null },
    });
  });

  it("says the run is continuing once its questions are answered", () => {
    const items = threadFor({
      ...buildView(["completed", "needs_input"], "needs_input"),
      inputs: { pending: [], hasAnswered: true },
    });

    expect(items.at(-1)).toMatchObject({
      kind: "working",
      text: "Agent 2 is continuing with your answer...",
    });
  });

  it("asks for approval of each tool call the run is waiting on, instead of a question", () => {
    const view = {
      ...buildView(["completed", "needs_input", "queued"], "needs_input"),
      approvals: {
        pending: [
          {
            approvalId: "a-1",
            agentId: "a-2",
            stepId: "",
            toolName: "rag_search",
            arguments: "{}",
          },
        ],
        hasDecided: false,
      },
    };
    const items = threadFor(view);

    expect(items.some((item) => item.kind === "input_request")).toBe(false);
    expect(items.find((item) => item.kind === "approval_request")).toMatchObject({
      card: { label: "Agent 2", needsInput: true, flagLabel: "Needs Approval" },
      approval: { approvalId: "a-1", toolName: "rag_search" },
    });
    // An older run in the conversation can't be decided from here.
    expect(
      buildThread({
        messages: [USER_MESSAGE, ACTIVITY],
        runViewsById: { "run-1": view },
        activeRunId: "run-2",
      }).some((item) => item.kind === "approval_request"),
    ).toBe(false);
  });

  it("says the run is continuing once its approvals are decided", () => {
    const items = threadFor({
      ...buildView(["completed", "needs_input"], "needs_input"),
      approvals: { pending: [], hasDecided: true },
    });

    expect(items.some((item) => item.kind === "input_request")).toBe(false);
    expect(items.at(-1)).toMatchObject({
      kind: "working",
      text: "Agent 2 is continuing after your decision...",
    });
  });

  it("says nothing about the outcome until the run is over, then shows the run's written summary", () => {
    const running = threadFor(buildView(["completed", "running"], "running"));
    expect(running.some((item) => item.kind === "execution_summary")).toBe(false);

    const done = threadFor(buildView(["completed", "completed"], "completed"));
    expect(done.map((item) => item.kind)).toEqual(["user", "execution", "execution_summary"]);
    expect(done.at(-1)).toMatchObject({
      runId: done[1].kind === "execution" ? done[1].run.runId : "",
    });

    const failed = threadFor(buildView(["completed", "failed"], "failed"));
    expect(failed.at(-1)).toMatchObject({ kind: "execution_summary" });
  });

  it("renders a workflow of any length as one card", () => {
    const statuses = Array.from({ length: 15 }, (_, stepIndex) =>
      stepIndex < 14 ? ("completed" as const) : ("running" as const),
    );

    const items = threadFor(buildView(statuses, "running"));

    expect(items.filter((item) => item.kind === "execution")).toHaveLength(1);
    expect(items.filter((item) => item.kind === "event")).toHaveLength(0);
  });

  it("gives a workflow result the run's details for its footer", () => {
    const outcome: ConversationMessage = {
      id: "message-3",
      kind: "assistant",
      text: "Done.",
      tone: "default",
      suggestedIntents: [],
      retryPayload: null,
      isWorkflowOutput: true,
    };
    const items = buildThread({
      messages: [USER_MESSAGE, ACTIVITY, outcome],
      runViewsById: {
        "run-1": {
          ...buildView(["completed"], "completed"),
          workflowVersion: 4,
          tokenLimit: 60000,
        },
      },
      activeRunId: null,
    });

    expect(items.at(-1)).toMatchObject({
      kind: "outcome",
      execution: {
        runId: "run-1",
        workflowName: "Any workflow",
        workflowVersion: 4,
        tokenLimit: 60000,
        totalTokens: null,
      },
    });
  });

  it("shows a structured result as a result card and anything else as the outcome message", () => {
    const structured: ConversationMessage = {
      id: "message-3",
      kind: "assistant",
      text: JSON.stringify({ requirements: [{ id: "R1", text: "A thing.", priority: "High" }] }),
      tone: "default",
      suggestedIntents: [],
      retryPayload: null,
    };
    const plain: ConversationMessage = { ...structured, id: "message-4", text: "All done." };
    const failed: ConversationMessage = { ...structured, id: "message-5", tone: "error" };

    const items = buildThread({
      messages: [structured, plain, failed],
      runViewsById: {},
      activeRunId: null,
    });

    expect(items.map((item) => item.kind)).toEqual(["result", "outcome", "outcome"]);
  });

  it("skips the simulated prototype's message kinds and runs it has no state for", () => {
    const items = buildThread({
      messages: [
        { id: "m1", kind: "execution", runId: "old" },
        { id: "m2", kind: "result", runId: "old" },
        { id: "m3", kind: "run_activity", runId: "unknown" },
      ],
      runViewsById: {},
      activeRunId: null,
    });

    expect(items).toEqual([]);
  });
});
