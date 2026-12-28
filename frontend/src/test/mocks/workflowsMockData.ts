/**
 * Seed data for the Workflows mock API. Workflows mirror the backend's `WorkflowResponse`: they
 * belong to a project, and their steps form a graph (`entryStepId` → `nextStepId`).
 */
import { MOCK_PRIMARY_PROJECT_ID } from "./projectsMockData";

/** Mirrors the backend's `WorkflowStepDto`. */
export interface MockWorkflowStep {
  stepId: string;
  type: string;
  objective: string;
  agentId: string | null;
  toolId: string | null;
  toolArguments: unknown;
  tags: string[];
  reads: string[];
  writes: string[];
  expectedOutput: unknown;
  stepBudget: unknown;
  semanticSummaryAllowed: boolean;
  retry: unknown;
  nextStepId: string | null;
  transitions: Array<{ when: string; targetStepId: string }>;
}

/** Mirrors the backend's `WorkflowResponse`. */
export interface MockWorkflow {
  id: string;
  projectId: string;
  workflowTypeId: string;
  name: string;
  description: string;
  entryStepId: string | null;
  version: number;
  isEnabled: boolean;
  /** "Active" or "Inactive". */
  status: string;
  inputDefinitions: Record<string, string> | null;
  maxTokens: number;
  maxCost: number;
  maxTurns: number;
  maxToolCalls: number;
  handoffPolicy: unknown;
  definitionHash: string;
  steps: MockWorkflowStep[];
  createdAt: string;
  updatedAt: string;
}

/** The backend's workflow-type registry (`GET /projects/{id}/workflow-types`), as it answers it. */
const limit = (field: string, name: string, required = true) => ({
  field,
  name,
  description: `${name} limit.`,
  required,
  min: 1,
  max: 10,
  ceiling: "max_orchestration_rounds",
});
const graph = { participants: null, roles: [], limits: [], builder: "WorkflowBuilder" };
const loops = { min: 1, max: 5, ceiling: "max_loop_iterations" };
export const MOCK_WORKFLOW_TYPES = [
  {
    ...graph,
    id: "sequential",
    code: "sequential",
    name: "Sequential Workflows",
    description: "Steps run one after another, each using what earlier steps produced.",
    family: "graph",
    available: true,
    features: ["routing", "loops"],
    loopIterations: loops,
  },
  {
    ...graph,
    id: "concurrent",
    code: "concurrent",
    name: "Concurrent (Fan-out / Fan-in) Workflows",
    description: "A step can run several agents at the same time.",
    family: "graph",
    available: true,
    features: ["parallel_agents", "routing", "loops"],
    loopIterations: loops,
  },
  {
    id: "group_chat",
    code: "group_chat",
    name: "Group Chat",
    description: "Participants share one conversation; an orchestrator agent picks who speaks.",
    family: "orchestration",
    builder: "GroupChatBuilder",
    available: true,
    features: ["responsibilities"],
    participants: { min: 2 },
    roles: [
      {
        field: "orchestratorAgentId",
        name: "Orchestrator",
        description: "Chooses the next speaker.",
      },
    ],
    limits: [limit("maxRounds", "Rounds")],
    loopIterations: null,
  },
  {
    id: "handoff",
    code: "handoff",
    name: "Handoff",
    description: "One agent works at a time and hands control to another.",
    family: "orchestration",
    builder: "HandoffBuilder",
    available: true,
    features: ["responsibilities", "start_agent", "handoff_routes"],
    participants: { min: 2 },
    roles: [],
    limits: [limit("maxHandoffs", "Handoffs")],
    loopIterations: null,
  },
  {
    id: "magentic",
    code: "magentic",
    name: "Magentic",
    description: "A manager agent plans and assigns the work.",
    family: "orchestration",
    builder: "MagenticBuilder",
    available: true,
    features: ["responsibilities"],
    participants: { min: 1 },
    roles: [
      {
        field: "managerAgentId",
        name: "Manager",
        description: "Plans and tracks progress.",
      },
    ],
    limits: [
      limit("maxRounds", "Rounds"),
      limit("maxStalls", "Stalls"),
      limit("maxResets", "Re-plans", false),
    ],
    loopIterations: null,
  },
] as const;

/** [type, objective, agent or tool id, variables the step writes]. */
type StepSeed = [
  type: string,
  objective: string,
  actorId: string | null,
  writes?: readonly string[],
];

function buildSteps(workflowId: string, stepSeeds: readonly StepSeed[]): MockWorkflowStep[] {
  const stepIds = stepSeeds.map((_, stepIndex) => `${workflowId}-step-${stepIndex + 1}`);
  return stepSeeds.map(([type, objective, actorId, writes = []], stepIndex) => ({
    stepId: stepIds[stepIndex],
    type,
    objective,
    agentId: type === "agent" ? actorId : null,
    toolId: type === "tool" || type === "integration" ? actorId : null,
    toolArguments: null,
    tags: [],
    reads: [],
    writes: [...writes],
    expectedOutput: null,
    stepBudget: null,
    semanticSummaryAllowed: false,
    retry: null,
    nextStepId: stepIds[stepIndex + 1] ?? null,
    transitions: [],
  }));
}

function buildWorkflow(
  seed: Pick<
    MockWorkflow,
    "id" | "name" | "description" | "version" | "isEnabled" | "updatedAt"
  > & {
    workflowTypeId?: string;
    steps: readonly StepSeed[];
  },
): MockWorkflow {
  const steps = buildSteps(seed.id, seed.steps);
  return {
    id: seed.id,
    projectId: MOCK_PRIMARY_PROJECT_ID,
    workflowTypeId: seed.workflowTypeId ?? "type-sequential",
    name: seed.name,
    description: seed.description,
    entryStepId: steps[0]?.stepId ?? null,
    version: seed.version,
    isEnabled: seed.isEnabled,
    status: seed.isEnabled ? "Active" : "Inactive",
    inputDefinitions: null,
    maxTokens: 200_000,
    maxCost: 20,
    maxTurns: 50,
    maxToolCalls: 100,
    handoffPolicy: null,
    definitionHash: `hash-${seed.id}-${seed.version}`,
    steps,
    createdAt: "2026-09-01T09:00:00Z",
    updatedAt: seed.updatedAt,
  };
}

export function createSeedWorkflows(): MockWorkflow[] {
  return [
    buildWorkflow({
      id: "workflow-prd-to-backlog",
      name: "PRD to Backlog",
      description:
        "Analyze a PRD, review requirements, generate stories and push approved items to Jira.",
      version: 3,
      isEnabled: true,
      workflowTypeId: "type-human-in-the-loop",
      updatedAt: "2026-10-01T09:00:00Z",
      steps: [
        ["trigger", "Start", null],
        ["agent", "PRD Analysis", "agent-prd-analyst"],
        ["approval", "Requirement Review", null],
        ["agent", "User Story Generation", "agent-ba"],
        ["approval", "Human Approval", null],
        ["integration", "Jira Action", "tool-jira-create-issues"],
        ["end", "End", null],
      ],
    }),
    buildWorkflow({
      id: "workflow-test-design",
      name: "Test Design Pipeline",
      description: "Turn approved requirements into test cases with coverage analysis.",
      version: 2,
      isEnabled: true,
      updatedAt: "2026-09-20T09:00:00Z",
      steps: [
        ["trigger", "Start", null],
        ["agent", "Requirement Analysis", "agent-qa"],
        ["tool", "Generate Test Cases", "tool-test-case-generator"],
        ["condition", "Coverage Check", null],
        ["approval", "QA Sign-off", null],
        ["end", "End", null],
      ],
    }),
    buildWorkflow({
      id: "workflow-code-review",
      name: "Code Review Flow",
      description: "Pull request analysis with architecture checks and developer sign-off.",
      version: 4,
      isEnabled: true,
      updatedAt: "2026-09-12T09:00:00Z",
      steps: [
        ["trigger", "Start", null],
        ["agent", "Code Analysis", "agent-developer", ["review_findings", "review_summary"]],
        ["tool", "Architecture Checks", "tool-architecture-rules"],
        ["approval", "Developer Sign-off", null],
        ["integration", "Post Review", "tool-github-comment"],
        ["end", "End", null],
      ],
    }),
    buildWorkflow({
      id: "workflow-sprint-summary",
      name: "Sprint Summary",
      description: "Weekly sprint health summary for project managers.",
      version: 1,
      isEnabled: false,
      updatedAt: "2026-10-09T08:30:00Z",
      steps: [
        ["trigger", "Start", null],
        ["agent", "Summarize Sprint", "agent-pm"],
        ["end", "End", null],
      ],
    }),
  ];
}
