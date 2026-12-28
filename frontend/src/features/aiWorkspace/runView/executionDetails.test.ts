import { describe, expect, it } from "vitest";
import { NO_APPROVALS } from "../approvals/runApprovals";
import { NO_INPUT_REQUESTS } from "../humanInput/runInputRequests";
import { readActivityEvent, type ActivityEvent } from "../liveActivity/runActivity";
import { deriveExecutionDetails, formatCompactTokens } from "./executionDetails";
import type { RunView, RunViewStep } from "./runViewTypes";

function step(
  id: string,
  status: RunViewStep["status"],
  withAgent = true,
  kind?: string,
): RunViewStep {
  return {
    id,
    label: `Task ${id}`,
    agents: withAgent ? [{ id: `agent-${id}`, name: `Agent ${id}`, description: "" }] : [],
    status,
    durationMs: null,
    startedAtMs: null,
    summary: null,
    ...(kind ? { kind } : {}),
  };
}

function view(steps: RunViewStep[], phase: RunView["phase"]): RunView {
  return {
    runId: "run-1",
    displayId: "EX-RUN1",
    workflowName: "Any workflow",
    workflowVersion: 2,
    phase,
    isCancelling: false,
    sourceDocuments: [],
    stepsSource: "loaded",
    startedAtMs: 0,
    endedAtMs: 134_000,
    steps,
    completedCount: steps.filter((item) => item.status === "completed").length,
    currentStep: null,
    approvals: NO_APPROVALS,
    inputs: NO_INPUT_REQUESTS,
  };
}

function event(
  eventType: string,
  stepId: string,
  data: Record<string, unknown> = {},
): ActivityEvent {
  const read = readActivityEvent({
    eventType,
    runId: "run-1",
    occurredAt: "2026-01-01T10:00:00Z",
    data: { stepId, agentId: `agent-${stepId}`, agentName: `Agent ${stepId}`, ...data },
  });
  if (!read) throw new Error("unreadable test event");
  return read;
}

describe("deriveExecutionDetails", () => {
  it("lists every step in order, pending ones included, with the model and tokens the run reported", () => {
    const details = deriveExecutionDetails(
      view([step("1", "completed"), step("2", "running"), step("3", "queued")], "running"),
      [
        event("StepCompleted", "1", {
          model: "gpt-x",
          usage: { inputTokens: 10, outputTokens: 5 },
        }),
      ],
    );

    expect(details.rows.map((row) => [row.id, row.status])).toEqual([
      ["1", "completed"],
      ["2", "running"],
      ["3", "queued"],
    ]);
    expect(details.rows[0]).toMatchObject({
      name: "Agent 1",
      description: "Task 1",
      model: "gpt-x",
    });
    expect(details.rows[0].usage?.totalTokens).toBe(15);
    expect(details.totalTokens).toBe(15);
    expect(details).toMatchObject({ totalSteps: 3, completedSteps: 1, skippedSteps: 0 });
  });

  it("names steps no agent performs by their kind, and reports no tokens when none were given", () => {
    const details = deriveExecutionDetails(
      view(
        [step("1", "completed", false, "tool"), step("2", "completed", false, "condition")],
        "completed",
      ),
      [],
    );

    expect(details.rows.map((row) => row.name)).toEqual(["Tool", "Condition"]);
    expect(details.totalTokens).toBeNull();
  });

  it("shows the agents that acted when the workflow's steps are unknown", () => {
    const details = deriveExecutionDetails({ ...view([], "running"), stepsSource: "unavailable" }, [
      event("StepStarted", "1"),
    ]);

    expect(details.rows.map((row) => row.name)).toEqual(["Agent 1"]);
  });

  it("counts steps a stopped run never reached as skipped", () => {
    const details = deriveExecutionDetails(
      view([step("1", "completed"), step("2", "failed"), step("3", "queued")], "failed"),
      [],
    );

    expect(details).toMatchObject({ failedSteps: 1, skippedSteps: 1 });
  });
});

describe("formatCompactTokens", () => {
  it("shortens thousands", () => {
    expect([950, 3600, 5900, 23_000].map(formatCompactTokens)).toEqual([
      "950",
      "3.6k",
      "5.9k",
      "23k",
    ]);
  });
});
