import { describe, expect, it } from "vitest";
import { resolveWorkflowForIntents } from "../services/workflowResolver";
import { WORKFLOW_INTENTS } from "../types";
import { MOCK_WORKFLOWS } from "./mockWorkflows";

// The result UI renders whatever these contain, so they must not promise things that are not there.
describe("workflow outputs", () => {
  it.each(MOCK_WORKFLOWS.map((workflow) => [workflow.name, workflow] as const))(
    "%s only lists deliverables that have content",
    (_name, workflow) => {
      for (const deliverable of workflow.outputs.deliverables) {
        expect(deliverable.preview.length, deliverable.name).toBeGreaterThan(0);
      }
    },
  );

  it.each(MOCK_WORKFLOWS.map((workflow) => [workflow.name, workflow] as const))(
    "%s counts its attention items accurately",
    (_name, workflow) => {
      for (const attentionItem of workflow.outputs.attention) {
        expect(attentionItem.count, attentionItem.title).toBe(attentionItem.affectedItems.length);
        expect(attentionItem.title).toContain(String(attentionItem.count));
      }
    },
  );

  it("gives every deliverable a unique id across the catalog", () => {
    const ids = MOCK_WORKFLOWS.flatMap((workflow) =>
      workflow.outputs.deliverables.map((deliverable) => deliverable.id),
    );

    expect(new Set(ids).size).toBe(ids.length);
  });

  it("only suggests follow-ups that have a workflow and are not the task just done", () => {
    for (const workflow of MOCK_WORKFLOWS) {
      for (const intent of workflow.outputs.followUpIntents) {
        expect(WORKFLOW_INTENTS).toContain(intent);
        expect(workflow.intents).not.toContain(intent);
        expect(resolveWorkflowForIntents([intent], MOCK_WORKFLOWS), intent).not.toBeNull();
      }
    }
  });

  it("merges the parts' findings, deliverables and next actions for a combined workflow", () => {
    const combined = resolveWorkflowForIntents(
      ["analyze_prd", "create_user_stories", "generate_test_cases"],
      MOCK_WORKFLOWS,
    );

    expect(combined?.outputs.title).toBe("All 3 tasks complete");
    expect(combined?.outputs.metrics).toHaveLength(12);
    expect(combined?.outputs.deliverables.map((deliverable) => deliverable.name)).toEqual([
      "Requirements summary",
      "Business rules register",
      "Dependency map",
      "Clarification list",
      "User story set",
      "Acceptance criteria",
      "Test case suite",
      "Coverage matrix",
    ]);
    expect(combined?.outputs.attention.map((attentionItem) => attentionItem.id)).toEqual([
      "prd-ambiguous-requirements",
      "stories-too-large",
      "tests-uncovered",
    ]);
  });
});
