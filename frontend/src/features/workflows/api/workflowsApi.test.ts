import { describe, expect, it } from "vitest";
import { buildStepDtos, normalizeWorkflowDetail, normalizeWorkflowSummary } from "./workflowsApi";

function step(stepId: string, fields: Record<string, unknown> = {}) {
  return { stepId, type: "agent", objective: stepId, nextStepId: null, ...fields };
}

describe("workflow normalization", () => {
  it("maps WorkflowResponse to a summary: status (or isEnabled), run stats are blank", () => {
    expect(
      normalizeWorkflowSummary({
        id: "w1",
        name: "Flow",
        description: "Does things",
        isEnabled: false,
        version: 4,
      }),
    ).toEqual({
      id: "w1",
      name: "Flow",
      description: "Does things",
      status: "inactive",
      version: "v4",
      runCount: null,
      approvedScope: "",
      lastRunAt: null,
    });
    expect(normalizeWorkflowSummary({ id: "w1", isEnabled: true }).status).toBe("active");
    // `status` wins over `isEnabled` when the backend sends one; only Active is active.
    expect(normalizeWorkflowSummary({ id: "w1", status: "ACTIVE" }).status).toBe("active");
    expect(normalizeWorkflowSummary({ id: "w1", status: "Inactive", isEnabled: true }).status).toBe(
      "inactive",
    );
    expect(normalizeWorkflowSummary({ id: "w1", status: "Draft", isEnabled: true }).status).toBe(
      "inactive",
    );

    expect(normalizeWorkflowSummary({ id: "w1", version: "three" }).version).toBe("");
  });

  it("rejects payloads without an id", () => {
    expect(() => normalizeWorkflowSummary({ name: "No id" })).toThrow(
      "Received an invalid workflow from the server.",
    );
  });

  it("orders steps along the entry → next chain, then lists branch steps", () => {
    const detail = normalizeWorkflowDetail({
      id: "w1",
      entryStepId: "start",
      version: 2,
      updatedAt: "2026-10-01T00:00:00Z",
      steps: [
        step("branch", { type: "condition" }),
        step("end", { type: "end" }),
        step("review", { type: "Human approval", nextStepId: "end" }),
        step("start", { type: "trigger", nextStepId: "review" }),
      ],
    });
    expect(detail.steps.map((workflowStep) => workflowStep.id)).toEqual([
      "start",
      "review",
      "end",
      "branch",
    ]);
    expect(detail.steps[1].type).toBe("approval");
    expect(detail.versions).toEqual([
      { version: "v2", publishedAt: "2026-10-01T00:00:00Z", note: "Current version" },
    ]);
    expect(detail.backendDefinition.entryStepId).toBe("start");
  });

  it("stops at a cycle instead of looping forever", () => {
    const detail = normalizeWorkflowDetail({
      id: "w1",
      entryStepId: "a",
      steps: [step("a", { nextStepId: "b" }), step("b", { nextStepId: "a" })],
    });
    expect(detail.steps.map((workflowStep) => workflowStep.id)).toEqual(["a", "b"]);
  });

  it("infers unknown step types from their links and shows the actor as the subtitle", () => {
    const detail = normalizeWorkflowDetail({
      id: "w1",
      steps: [
        step("calls-tool", { type: "custom", toolId: "jira" }),
        step("runs-agent", { type: "custom", agentId: "agent-ba" }),
        step("untitled", { type: "agent", objective: "" }),
      ],
    });
    expect(detail.steps.map(({ type, subtitle }) => [type, subtitle])).toEqual([
      ["tool", "jira"],
      ["agent", "agent-ba"],
      ["agent", ""],
    ]);
    expect(detail.steps[2].title).toBe("untitled");
    expect(detail.versions).toEqual([]);
  });

  it("keeps backend-only fields and reads optional limits defensively", () => {
    const detail = normalizeWorkflowDetail({
      id: "w1",
      workflowTypeId: "type-1",
      inputDefinitions: { prd: "file", count: 3 },
      maxTokens: 1000,
      maxCost: Number.NaN,
      handoffPolicy: { mode: "auto" },
      steps: [step("only", { retry: { attempts: 2 } })],
    });
    expect(detail.maxTokens).toBe(1000);
    expect(detail.backendDefinition).toMatchObject({
      workflowTypeId: "type-1",
      entryStepId: null,
      inputDefinitions: { prd: "file", count: "" },
      maxCost: null,
      handoffPolicy: { mode: "auto" },
    });
    expect(detail.backendDefinition.stepsById.only).toMatchObject({ retry: { attempts: 2 } });
  });
});

describe("buildStepDtos", () => {
  const stepsById = {
    s1: step("s1", {
      agentId: "agent-old",
      reads: ["prd"],
      transitions: [{ when: "x", targetStepId: "step-k2" }],
    }),
  };

  it("chains steps in order, keeps stored fields and maps Performed by to agentId/toolId", () => {
    const dtos = buildStepDtos(
      [
        {
          id: "s1",
          draftKey: "s1",
          type: "agent",
          title: " Analyze ",
          subtitle: "agent-new",
          parallelAgentIds: [],
          outputVariable: "",
        },
        {
          id: null,
          draftKey: "k2",
          type: "tool",
          title: "Call tool",
          subtitle: " ",
          parallelAgentIds: [],
          outputVariable: "",
        },
        {
          id: null,
          draftKey: "k3",
          type: "approval",
          title: "Approve",
          subtitle: "PO",
          parallelAgentIds: [],
          outputVariable: "",
        },
      ],
      stepsById,
    );
    expect(dtos.map((dto) => dto.stepId)).toEqual(["s1", "step-k2", "step-k3"]);
    expect(dtos.map((dto) => dto.nextStepId)).toEqual(["step-k2", "step-k3", null]);
    expect(dtos[0]).toMatchObject({
      objective: "Analyze",
      agentId: "agent-new",
      reads: ["prd"],
      writes: ["s1_result"],
      transitions: [{ when: "x", targetStepId: "step-k2" }],
    });
    expect(dtos[1]).toMatchObject({
      type: "tool",
      toolId: null,
      reads: ["s1_result"],
      writes: ["step_k2_result"],
    });
    // An approval step produces nothing; it still reads the step before it.
    expect(dtos[2]).toMatchObject({ reads: ["step_k2_result"], writes: [] });
    // Approval steps have no performer field on the backend.
    expect(dtos[2]).not.toHaveProperty("agentId");
    expect(dtos[2]).not.toHaveProperty("toolId");
  });
});

describe("step output variable (writes)", () => {
  const storedStepId = "s1";
  const draftFor = (outputVariable: string) => ({
    id: storedStepId,
    draftKey: storedStepId,
    type: "agent" as const,
    title: "Analyze",
    subtitle: "agent-1",
    parallelAgentIds: [],
    outputVariable,
  });
  const storedFields = {
    agentId: "agent-1",
    reads: ["prd"],
    transitions: [{ when: "approved", targetStepId: storedStepId }],
  };

  it("reads the first stored write as the output variable", () => {
    const detail = normalizeWorkflowDetail({
      id: "w1",
      entryStepId: "multi",
      steps: [
        step("multi", { writes: ["summary", "details"], nextStepId: "none" }),
        step("none", { writes: [] }),
      ],
    });
    expect(detail.steps.map((workflowStep) => workflowStep.outputVariable)).toEqual([
      "summary",
      "",
    ]);
  });

  it("sends the stored writes back unchanged when the field is untouched", () => {
    const [singleWriteDto] = buildStepDtos([draftFor("summary")], {
      [storedStepId]: step(storedStepId, { ...storedFields, writes: ["summary"] }),
    });
    expect(singleWriteDto.writes).toEqual(["summary"]);

    const [multiWriteDto] = buildStepDtos([draftFor("summary")], {
      [storedStepId]: step(storedStepId, { ...storedFields, writes: ["summary", "details"] }),
    });
    expect(multiWriteDto.writes).toEqual(["summary", "details"]);
  });

  it("sends the trimmed name as the only write when the field is set or changed", () => {
    const [setDto] = buildStepDtos([draftFor("  answer ")], {
      [storedStepId]: step(storedStepId, { ...storedFields, writes: [] }),
    });
    expect(setDto.writes).toEqual(["answer"]);

    const [changedDto] = buildStepDtos([draftFor("answer")], {
      [storedStepId]: step(storedStepId, { ...storedFields, writes: ["summary", "details"] }),
    });
    expect(changedDto.writes).toEqual(["answer"]);
  });

  it("names the write after the step when the field is cleared, or a new step left blank", () => {
    const [clearedDto] = buildStepDtos([draftFor("")], {
      [storedStepId]: step(storedStepId, { ...storedFields, writes: ["summary"] }),
    });
    expect(clearedDto.writes).toEqual(["s1_result"]);

    const [whitespaceDto] = buildStepDtos([draftFor("   ")], {
      [storedStepId]: step(storedStepId, { ...storedFields, writes: ["summary"] }),
    });
    expect(whitespaceDto.writes).toEqual(["s1_result"]);

    const [newStepDto] = buildStepDtos([{ ...draftFor(""), id: null, draftKey: "new" }], {});
    expect(newStepDto.writes).toEqual(["step_new_result"]);
  });

  it("keeps reads and transitions when the output variable changes", () => {
    const [dto] = buildStepDtos([draftFor("answer")], {
      [storedStepId]: step(storedStepId, { ...storedFields, writes: ["summary"] }),
    });
    expect(dto).toMatchObject({
      reads: ["prd"],
      transitions: [{ when: "approved", targetStepId: storedStepId }],
      writes: ["answer"],
    });
  });
});

describe("parallel agents (concurrent workflows)", () => {
  const draft = (
    draftKey: string,
    type: "trigger" | "agent" | "tool" | "end",
    agents: { subtitle?: string; parallelAgentIds?: string[] } = {},
  ) => ({
    id: null,
    draftKey,
    type,
    title: draftKey,
    subtitle: agents.subtitle ?? "",
    parallelAgentIds: agents.parallelAgentIds ?? [],
    outputVariable: "",
  });

  it("sends a step's agents as parallelAgentIds with agentId null, chained by nextStepId", () => {
    const dtos = buildStepDtos(
      [
        draft("start", "trigger"),
        draft("review", "agent", { parallelAgentIds: ["agent-2", " ", "agent-3"] }),
        draft("solo", "agent", { parallelAgentIds: ["agent-4", ""] }),
        draft("tool", "tool", { subtitle: "tool-1" }),
        draft("end", "end"),
      ],
      {},
    );
    expect(dtos.map((dto) => dto.nextStepId)).toEqual([
      "step-review",
      "step-solo",
      "step-tool",
      "step-end",
      null,
    ]);
    expect(dtos.every((dto) => dto.transitions.length === 0)).toBe(true);
    expect(dtos[1]).toMatchObject({ agentId: null, parallelAgentIds: ["agent-2", "agent-3"] });
    // Unpicked agents are dropped; one agent left is the step's own agent.
    expect(dtos[2]).toMatchObject({ agentId: "agent-4", parallelAgentIds: [] });
    expect(dtos[3]).toMatchObject({ toolId: "tool-1", parallelAgentIds: [] });
  });

  it("passes each step's output to the next, and each parallel agent's reply after a fan-out", () => {
    const dtos = buildStepDtos(
      [
        draft("start", "trigger"),
        { ...draft("first", "agent", { subtitle: "agent-1" }), outputVariable: "analysis" },
        draft("review", "agent", { parallelAgentIds: ["agent-2", "agent-3"] }),
        draft("summary", "agent", { subtitle: "agent-4" }),
        draft("end", "end"),
      ],
      {},
    );
    expect(dtos.map(({ reads, writes }) => ({ reads, writes }))).toEqual([
      { reads: [], writes: [] },
      { reads: [], writes: ["analysis"] },
      { reads: ["analysis"], writes: ["step_review_result"] },
      {
        reads: ["step_review_result", "step-review.agent-2", "step-review.agent-3"],
        writes: ["step_summary_result"],
      },
      { reads: ["step_summary_result"], writes: [] },
    ]);
  });

  it("keeps stored reads of earlier steps and inputs, and drops reads of later steps", () => {
    const dtos = buildStepDtos(
      [
        { ...draft("b", "agent", { subtitle: "agent-2" }), id: "b", outputVariable: "b_out" },
        { ...draft("a", "agent", { subtitle: "agent-1" }), id: "a", outputVariable: "a_out" },
      ],
      {
        b: step("b", { reads: ["prd", "a_out"], writes: ["b_out"] }),
        a: step("a", { reads: ["prd"], writes: ["a_out"] }),
      },
    );
    expect(dtos[0].reads).toEqual(["prd"]);
    expect(dtos[1].reads).toEqual(["prd", "b_out"]);
  });

  it("drops old parallel transitions and transitions to steps that are gone", () => {
    const dtos = buildStepDtos(
      [
        { ...draft("ingest", "agent", { subtitle: "agent-1" }), id: "ingest" },
        { ...draft("review", "agent"), id: "review" },
      ],
      {
        ingest: step("ingest", {
          transitions: [
            { when: "parallel", targetStepId: "review" },
            { when: "approved", targetStepId: "step-draft-gone" },
            { when: "approved", targetStepId: "review" },
          ],
        }),
      },
    );
    expect(dtos[0].transitions).toEqual([{ when: "approved", targetStepId: "review" }]);
    expect(dtos[0].nextStepId).toBe("review");
  });

  it("reads parallelAgentIds back, following the nextStepId chain", () => {
    const detail = normalizeWorkflowDetail({
      id: "w1",
      entryStepId: "agent-1-step",
      steps: [
        step("agent-4-step", { type: "Agent", agentId: "agent-4", nextStepId: "end" }),
        step("agent-1-step", { type: "Agent", agentId: "agent-1", nextStepId: "parallel-review" }),
        step("parallel-review", {
          type: "Agent",
          agentId: null,
          parallelAgentIds: ["agent-2", "agent-3"],
          nextStepId: "agent-4-step",
        }),
        step("end", { type: "end" }),
        step("one-listed", { type: "Agent", agentId: null, parallelAgentIds: ["agent-5"] }),
      ],
    });
    expect(
      detail.steps.map(({ id, subtitle, parallelAgentIds }) => [id, subtitle, parallelAgentIds]),
    ).toEqual([
      ["agent-1-step", "agent-1", []],
      ["parallel-review", "", ["agent-2", "agent-3"]],
      ["agent-4-step", "agent-4", []],
      ["end", "", []],
      ["one-listed", "agent-5", []],
    ]);
  });
});
