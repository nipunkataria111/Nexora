import { describe, expect, it } from "vitest";
import { createManualScheduler } from "../../../test/manualScheduler";
import { MOCK_WORKFLOWS } from "../mock/mockWorkflows";
import { createMockAiWorkspaceService } from "./aiWorkspaceService";
import type { ApprovalDecision, RunEvent } from "../types";
import type { IntentClassifier } from "./intentClassifier";
import { resolveWorkflowForIntents } from "./workflowResolver";

const projectContext = {
  projectId: "project-1",
  projectName: "Healthcare Claims Platform",
  attachments: [],
};

async function interpret(request: string, classifier?: IntentClassifier) {
  const manualScheduler = createManualScheduler();
  const service = createMockAiWorkspaceService({
    scheduler: manualScheduler.scheduler,
    classifier,
  });
  const interpretation = service.interpretRequest({ request, ...projectContext });
  manualScheduler.runAll();
  return interpretation;
}

describe("resolveWorkflowForIntents", () => {
  it("returns the catalog workflow built for exactly that task", () => {
    expect(resolveWorkflowForIntents(["analyze_prd"], MOCK_WORKFLOWS)?.name).toBe("Analyze PRD");
    expect(
      resolveWorkflowForIntents(
        ["analyze_prd", "create_user_stories", "generate_jira_backlog"],
        MOCK_WORKFLOWS,
      )?.name,
    ).toBe("PRD to Backlog");
  });

  it("chains single-task workflows when no workflow covers the combination", () => {
    const combinedWorkflow = resolveWorkflowForIntents(
      ["analyze_prd", "create_user_stories", "generate_test_cases"],
      MOCK_WORKFLOWS,
    );

    expect(combinedWorkflow?.name).toBe("Analyze PRD + Create User Stories + Generate Test Cases");
    expect(combinedWorkflow?.steps).toHaveLength(6 + 4 + 4);
    expect(new Set(combinedWorkflow?.steps.map((step) => step.id)).size).toBe(14);
    expect(combinedWorkflow?.agents.map((agent) => agent.id)).toEqual(
      expect.arrayContaining(combinedWorkflow?.steps.map((step) => step.agentId) ?? []),
    );
    // Follow-ups already covered by the combined tasks are not offered again.
    expect(combinedWorkflow?.outputs.followUpIntents).toEqual([
      "analyze_requirements",
      "generate_jira_backlog",
    ]);
  });

  it("returns null when there is nothing to resolve", () => {
    expect(resolveWorkflowForIntents([], MOCK_WORKFLOWS)).toBeNull();
  });
});

describe("mock AI workspace service", () => {
  it.each([
    ["Analyze the PRD", "Analyze PRD"],
    ["Analyze the FSD", "Analyze FSD"],
    ["Create user stories", "Create User Stories"],
    ["Generate test cases", "Generate Test Cases"],
    ["Generate a Jira backlog", "Generate Jira Backlog"],
    ["Find missing requirements", "Analyze Requirements"],
  ])("selects a different workflow for %j", async (request, expectedWorkflowName) => {
    const interpretation = await interpret(request);

    expect(interpretation).toMatchObject({ status: "matched" });
    if (interpretation.status === "matched") {
      expect(interpretation.workflow.name).toBe(expectedWorkflowName);
    }
  });

  it("assigns agents from the workflow definition, one per step", async () => {
    const interpretation = await interpret("Analyze the PRD");

    expect(interpretation.status).toBe("matched");
    if (interpretation.status === "matched") {
      const { workflow } = interpretation;
      expect(workflow.steps.map((step) => step.name)).toEqual([
        "Ingest document",
        "Extract requirements",
        "Analyze business rules",
        "Analyze dependencies",
        "Validate requirements",
        "Generate summary",
      ]);
      for (const step of workflow.steps) {
        expect(workflow.agents.some((agent) => agent.id === step.agentId)).toBe(true);
      }
    }
  });

  it("asks for clarification instead of guessing when nothing matches", async () => {
    const interpretation = await interpret("What is the weather like today?");

    expect(interpretation.status).toBe("needs_clarification");
    if (interpretation.status === "needs_clarification") {
      expect(interpretation.suggestedIntents.length).toBeGreaterThan(0);
    }
  });

  it("asks for clarification when the catalog cannot fulfil the matched tasks", async () => {
    const classifier: IntentClassifier = {
      classify: () => Promise.resolve({ intents: ["analyze_prd"], confidence: "high" }),
    };
    const manualScheduler = createManualScheduler();
    const service = createMockAiWorkspaceService({
      catalog: [],
      classifier,
      scheduler: manualScheduler.scheduler,
    });
    const interpretation = service.interpretRequest({
      request: "Analyze the PRD",
      ...projectContext,
    });
    manualScheduler.runAll();

    await expect(interpretation).resolves.toMatchObject({ status: "needs_clarification" });
  });

  it("uses an injected classifier in place of the rule-based one", async () => {
    const classifier: IntentClassifier = {
      classify: () => Promise.resolve({ intents: ["generate_test_cases"], confidence: "medium" }),
    };
    const interpretation = await interpret("anything at all", classifier);

    expect(interpretation).toMatchObject({ status: "matched", confidence: "medium" });
  });
});

describe("attachments", () => {
  it("lets a file name alone select the workflow", async () => {
    const manualScheduler = createManualScheduler();
    const service = createMockAiWorkspaceService({ scheduler: manualScheduler.scheduler });
    const interpretation = service.interpretRequest({
      ...projectContext,
      request: "",
      attachments: [
        {
          id: "file-1",
          name: "PRD_Healthcare_Claims_v2.pdf",
          sizeBytes: 1024,
          mimeType: "application/pdf",
        },
      ],
    });
    manualScheduler.runAll();

    await expect(interpretation).resolves.toMatchObject({
      status: "matched",
      workflow: { name: "Analyze PRD" },
    });
  });
});

describe("resolveApproval", () => {
  const prdWorkflow = MOCK_WORKFLOWS.find((workflow) => workflow.id === "workflow-analyze-prd");
  if (!prdWorkflow) throw new Error("Missing mock workflow");
  const approvalStep = prdWorkflow.steps.find((step) => step.approval);
  if (!approvalStep) throw new Error("Expected an approval step");

  function startPausedRun() {
    const manualScheduler = createManualScheduler();
    const service = createMockAiWorkspaceService({ scheduler: manualScheduler.scheduler });
    const events: RunEvent[] = [];
    service.startRun(
      {
        runId: "run-1",
        workflow: prdWorkflow!,
        request: "Analyze the PRD",
        fromStepIndex: 0,
        attempt: 1,
      },
      (event) => events.push(event),
    );
    manualScheduler.runAll();
    events.length = 0;
    return { service, manualScheduler, events };
  }

  const decision = (value: ApprovalDecision, comment: string | null = null) => ({
    runId: "run-1",
    stepId: approvalStep.id,
    decision: value,
    comment,
  });

  it("completes the approved step and carries the run to the end", () => {
    const { service, manualScheduler, events } = startPausedRun();

    service.resolveApproval(decision("approve"), (event) => events.push(event));
    manualScheduler.runAll();

    expect(events[0]).toMatchObject({ type: "step_completed", stepId: approvalStep.id });
    expect(events[events.length - 1]).toEqual({ type: "run_completed", runId: "run-1" });
  });

  it("fails the step on rejection and does nothing further", () => {
    const { service, manualScheduler, events } = startPausedRun();

    service.resolveApproval(decision("reject"), (event) => events.push(event));
    manualScheduler.runAll();

    expect(events).toEqual([
      expect.objectContaining({ type: "step_failed", stepId: approvalStep.id }),
    ]);
  });

  it("redoes the step and asks again, with each request one revision higher", () => {
    const { service, manualScheduler, events } = startPausedRun();

    service.resolveApproval(decision("request_changes", "Be specific"), (event) =>
      events.push(event),
    );
    manualScheduler.runAll();
    service.resolveApproval(decision("request_changes", "Again"), (event) => events.push(event));
    manualScheduler.runAll();

    const requests = events.flatMap((event) =>
      event.type === "approval_requested" ? [event.request.revision] : [],
    );
    expect(requests).toEqual([1, 2]);
  });

  it("throws NOT_FOUND for a run it does not know", () => {
    const { service } = startPausedRun();

    expect(() =>
      service.resolveApproval({ ...decision("approve"), runId: "unknown" }, () => undefined),
    ).toThrowError(expect.objectContaining({ code: "NOT_FOUND" }));
  });
});
