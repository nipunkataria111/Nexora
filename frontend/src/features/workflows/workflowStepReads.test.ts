import { describe, expect, it } from "vitest";
import { buildStepGraph } from "./api/workflowsApi";
import type { WorkflowStepDraft } from "./types";
import { describeStepReads, planSteps, toAgentSourceId } from "./workflowStepReads";

function draft(
  draftKey: string,
  type: WorkflowStepDraft["type"],
  options: Partial<WorkflowStepDraft> = {},
): WorkflowStepDraft {
  return {
    id: null,
    draftKey,
    type,
    title: draftKey,
    subtitle: "",
    parallelAgentIds: [],
    outputVariable: "",
    ...options,
  };
}

/** Trigger, three agents in a row (1, 2, 3), the step that picks what it reads, End. */
function workflowWith(readsFrom?: string[]) {
  return [
    draft("start", "trigger"),
    draft("one", "agent", { subtitle: "agent-1", outputVariable: "one_out" }),
    draft("two", "agent", { subtitle: "agent-2", outputVariable: "two_out" }),
    draft("three", "agent", { subtitle: "agent-3", outputVariable: "three_out" }),
    draft("four", "agent", { subtitle: "agent-4", readsFrom }),
    draft("end", "end"),
  ];
}

const readsOf = (steps: WorkflowStepDraft[], draftKey: string) =>
  planSteps(steps, {}).find((plan) => plan.step.draftKey === draftKey)?.reads;

describe("Reads from", () => {
  it("reads the step before it when nothing was picked (as before)", () => {
    expect(readsOf(workflowWith(), "four")).toEqual(["three_out"]);
    expect(describeStepReads(workflowWith(), {}, "four")).toMatchObject({
      selectedIds: ["three"],
      fallbackIds: ["three"],
    });
  });

  it("reads exactly the steps picked, e.g. agent 1 and agent 3", () => {
    const steps = workflowWith(["one", "three"]);
    expect(readsOf(steps, "four")).toEqual(["one_out", "three_out"]);
    const { options, selectedIds } = describeStepReads(steps, {}, "four");
    expect(options.map((option) => [option.id, option.performerId])).toEqual([
      ["one", "agent-1"],
      ["two", "agent-2"],
      ["three", "agent-3"],
    ]);
    expect(selectedIds).toEqual(["one", "three"]);
  });

  it("falls back to the step before it when every pick is cleared", () => {
    const steps = workflowWith([]);
    expect(readsOf(steps, "four")).toEqual(["three_out"]);
    expect(describeStepReads(steps, {}, "four")).toMatchObject({
      selectedIds: [],
      fallbackIds: ["three"],
    });
  });

  it("ignores picks that are no longer before the step, and keeps workflow inputs it read", () => {
    const steps = [
      draft("start", "trigger"),
      draft("one", "agent", { id: "one", subtitle: "agent-1", outputVariable: "one_out" }),
      draft("two", "agent", {
        id: "two",
        subtitle: "agent-2",
        readsFrom: ["one", "three", "gone"],
      }),
      draft("three", "agent", { subtitle: "agent-3", outputVariable: "three_out" }),
    ];
    const stored = { two: { stepId: "two", reads: ["prd", "three_out"], writes: [] } };
    expect(planSteps(steps, stored)[2].reads).toEqual(["prd", "one_out"]);
    expect(describeStepReads(steps, stored, "two").options.map((option) => option.id)).toEqual([
      "one",
    ]);
  });

  it("lists a parallel step's agents separately and reads only the agents picked", () => {
    const steps = [
      draft("start", "trigger"),
      draft("review", "agent", { parallelAgentIds: ["agent-2", "agent-3"] }),
      draft("summary", "agent", {
        subtitle: "agent-4",
        readsFrom: [toAgentSourceId("review", "agent-3")],
      }),
    ];
    expect(planSteps(steps, {})[2].reads).toEqual(["step-review.agent-3"]);
    const { options, selectedIds } = describeStepReads(steps, {}, "summary");
    expect(options.map((option) => [option.id, option.performerId])).toEqual([
      ["review#agent-2", "agent-2"],
      ["review#agent-3", "agent-3"],
    ]);
    expect(selectedIds).toEqual(["review#agent-3"]);

    // Every agent picked reads the whole step, as an automatic read does.
    const all = steps.map((step) =>
      step.draftKey === "summary"
        ? { ...step, readsFrom: ["review#agent-2", "review#agent-3"] }
        : step,
    );
    expect(planSteps(all, {})[2].reads).toEqual([
      "step_review_result",
      "step-review.agent-2",
      "step-review.agent-3",
    ]);
  });

  it("shows a saved step's stored reads as picked", () => {
    const steps = [
      draft("one", "agent", { id: "one", subtitle: "agent-1", outputVariable: "one_out" }),
      draft("two", "agent", { id: "two", subtitle: "agent-2", outputVariable: "two_out" }),
      draft("three", "agent", { id: "three", subtitle: "agent-3" }),
    ];
    const stored = {
      one: { stepId: "one", writes: ["one_out"] },
      two: { stepId: "two", writes: ["two_out"] },
      three: { stepId: "three", reads: ["one_out", "two_out"] },
    };
    expect(describeStepReads(steps, stored, "three").selectedIds).toEqual(["one", "two"]);
  });
});

describe("a question step's answer", () => {
  const steps = [
    draft("start", "trigger"),
    draft("research", "agent", { subtitle: "agent-1", outputVariable: "research_out" }),
    draft("market", "approval", { title: "Which market?" }),
    draft("write", "agent", { subtitle: "agent-2", outputVariable: "write_out" }),
    draft("publish", "agent", { subtitle: "agent-3" }),
  ];

  it("is read by the next step, together with the work before the question", () => {
    expect(readsOf(steps, "write")).toEqual(["research_out", "step_market_answer"]);
    expect(describeStepReads(steps, {}, "write")).toMatchObject({
      selectedIds: ["research", "market"],
      fallbackIds: ["research", "market"],
    });
  });

  it("is not carried past the step that used it", () => {
    expect(readsOf(steps, "publish")).toEqual(["write_out"]);
  });

  it("is saved under the step's key, keeps the stored choices and has no made-up question", () => {
    const graph = buildStepGraph(steps.slice(1, 4), {});
    expect(graph.steps[1]).toEqual({
      key: "which-market",
      type: "human_input",
      question: "Which market?",
      reads: [],
      writes: ["which_market_answer"],
    });
    expect(graph.steps[2]).toMatchObject({ reads: ["research_out", "which_market_answer"] });

    const stored = { ask: { stepId: "ask", question: "Which?", options: ["a", "b"] } };
    const saved = buildStepGraph(
      [draft("ask", "approval", { id: "ask", title: "Which?" })],
      stored,
    );
    expect(saved.steps[0]).toMatchObject({ options: ["a", "b"] });
    expect(saved.steps.at(-1)).toMatchObject({ type: "terminal", reads: ["ask_answer"] });
  });
});
