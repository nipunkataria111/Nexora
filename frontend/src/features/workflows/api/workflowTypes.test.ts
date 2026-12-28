import { describe, expect, it } from "vitest";
import type { WorkflowStepDraft, WorkflowType } from "../types";
import {
  buildOrchestrationGraph,
  buildStepGraph,
  END_BRANCH_TARGET,
  normalizeWorkflowDetail,
  normalizeWorkflowType,
} from "./workflowsApi";

const GROUP_CHAT = normalizeWorkflowType({
  code: "group_chat",
  name: "Group Chat",
  description: "Shared conversation.",
  family: "orchestration",
  builder: "GroupChatBuilder",
  available: true,
  features: ["responsibilities"],
  participants: { min: 2 },
  roles: [
    {
      field: "orchestratorAgentId",
      name: "Orchestrator",
      description: "",
    },
  ],
  limits: [{ field: "maxRounds", name: "Rounds", description: "", required: true, min: 1, max: 8 }],
  loopIterations: null,
});

function draft(
  overrides: Partial<WorkflowStepDraft> & Pick<WorkflowStepDraft, "draftKey" | "type" | "title">,
) {
  return { id: null, subtitle: "", parallelAgentIds: [], outputVariable: "", ...overrides };
}

describe("workflow types from the backend registry", () => {
  it("keeps everything the builder needs and nothing else decides a type", () => {
    expect(GROUP_CHAT).toMatchObject({
      id: "group_chat",
      family: "orchestration",
      available: true,
      participants: { min: 2 },
      roles: [{ field: "orchestratorAgentId" }],
      limits: [{ field: "maxRounds", required: true, min: 1, max: 8 }],
    });
    const unavailable = normalizeWorkflowType({
      code: "x",
      name: "X",
      family: "graph",
      available: false,
    });
    expect(unavailable).toMatchObject({
      family: "graph",
      available: false,
      features: [],
      roles: [],
      limits: [],
    });
  });
});

describe("branches and loops", () => {
  it("writes a condition step's branches, a default branch and a limited loop back", () => {
    const steps = [
      draft({ draftKey: "write", id: "write", type: "agent", title: "Write", subtitle: "writer" }),
      draft({
        draftKey: "review",
        id: "review",
        type: "condition",
        title: "Review",
        subtitle: "reviewer",
        routing: { mode: "agent", variable: "" },
        branches: [
          { label: "revise", targetKey: "write", isDefault: false, maxIterations: "2" },
          { label: "", targetKey: END_BRANCH_TARGET, isDefault: true, maxIterations: "" },
        ],
      }),
    ];
    const graph = buildStepGraph(steps, {});
    const review = graph.steps.find((step) => step.key === "review");
    expect(review).toMatchObject({ type: "agentic_router", agentId: "reviewer" });
    expect(graph.edges).toEqual([
      { from: "write", to: "review" },
      { from: "review", to: "write", when: "revise", maxIterations: 2 },
      { from: "review", to: "end", default: true },
    ]);
  });

  it("decides by a variable's value without an agent", () => {
    const steps = [
      draft({
        draftKey: "route",
        type: "condition",
        title: "Route",
        routing: { mode: "variable", variable: "answer" },
        branches: [
          { label: "yes", targetKey: END_BRANCH_TARGET, isDefault: false, maxIterations: "" },
        ],
      }),
    ];
    const graph = buildStepGraph(steps, {});
    expect(graph.steps[0]).toEqual({ key: "route", type: "router", reads: ["answer"], writes: [] });
    expect(graph.edges).toEqual([{ from: "route", to: "end", when: "yes" }]);
  });

  it("reads branches back from the stored edges", () => {
    const detail = normalizeWorkflowDetail({
      id: "w1",
      name: "Loop",
      status: "draft",
      workflowType: "sequential",
      entryStepKey: "write",
      steps: [
        { key: "write", type: "agent", agentId: "a1", reads: [], writes: ["draft"] },
        { key: "review", type: "router", reads: ["verdict"], writes: [] },
        { key: "end", type: "terminal", reads: ["draft"] },
      ],
      edges: [
        { from: "write", to: "review" },
        { from: "review", to: "write", when: "again", maxIterations: 3 },
        { from: "review", to: "end", default: true },
      ],
    });
    const review = detail.steps.find((step) => step.id === "review");
    expect(review?.routing).toEqual({ mode: "variable", variable: "verdict" });
    expect(review?.branches).toEqual([
      { label: "again", targetKey: "write", isDefault: false, maxIterations: "3" },
      { label: "", targetKey: "end", isDefault: true, maxIterations: "" },
    ]);
    expect(detail.backendDefinition.workflowTypeId).toBe("sequential");
  });
});

describe("orchestration workflows", () => {
  const detail = normalizeWorkflowDetail({
    id: "w2",
    name: "Team",
    status: "draft",
    workflowType: "group_chat",
    entryStepKey: "group_chat",
    inputDefinitions: { topic: { type: "string" } },
    steps: [
      {
        key: "group_chat",
        type: "group_chat",
        participants: [{ agentId: "a1", responsibility: "writes" }, { agentId: "a2" }],
        orchestratorAgentId: "boss",
        maxRounds: 4,
        reads: ["topic"],
        writes: ["group_chat_result"],
      },
      { key: "end", type: "terminal", reads: ["group_chat_result"] },
    ],
    edges: [{ from: "group_chat", to: "end" }],
  });

  it("reads the team: participants, role agents and limits, whatever the type", () => {
    expect(detail.orchestration).toEqual({
      stepKey: "group_chat",
      participants: [
        { agentId: "a1", responsibility: "writes" },
        { agentId: "a2", responsibility: "" },
      ],
      roles: { orchestratorAgentId: "boss" },
      limits: { maxRounds: "4" },
      startAgentId: "",
      handoffs: [],
    });
    // run views list every agent taking part
    expect(detail.steps[0]).toMatchObject({
      type: "orchestration",
      parallelAgentIds: ["a1", "a2", "boss"],
    });
  });

  it("writes only the settings its type takes", () => {
    const settings = {
      ...detail.orchestration!,
      limits: { maxRounds: "6" },
      startAgentId: "a1", // not a group chat setting: dropped
      handoffs: [{ from: "a1", to: ["a2"], description: "" }], // not a group chat setting: dropped
    };
    const graph = buildOrchestrationGraph(
      settings,
      GROUP_CHAT as WorkflowType,
      detail.backendDefinition,
    );
    expect(graph).toEqual({
      entryStepKey: "group_chat",
      steps: [
        {
          key: "group_chat",
          type: "group_chat",
          participants: [{ agentId: "a1", responsibility: "writes" }, { agentId: "a2" }],
          orchestratorAgentId: "boss",
          maxRounds: 6,
          reads: ["topic"],
          writes: ["group_chat_result"],
        },
        { key: "end", type: "terminal", reads: ["group_chat_result"], writes: [] },
      ],
      edges: [{ from: "group_chat", to: "end" }],
    });
  });
});
