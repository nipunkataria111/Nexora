/** Active workflows can run; inactive ones can't. */
export const WORKFLOW_STATUSES = ["active", "inactive"] as const;
export type WorkflowStatus = (typeof WORKFLOW_STATUSES)[number];

export const WORKFLOW_STEP_TYPES = [
  "trigger",
  "agent",
  "tool",
  "approval",
  "condition",
  "integration",
  "orchestration",
  "end",
] as const;
export type WorkflowStepType = (typeof WORKFLOW_STEP_TYPES)[number];

/** Progress of one step in the latest (or a simulated) run. */
export const WORKFLOW_STEP_RUN_STATES = [
  "pending",
  "running",
  "completed",
  "approval_required",
  "failed",
] as const;
export type WorkflowStepRunState = (typeof WORKFLOW_STEP_RUN_STATES)[number];

/** Overall state of the latest run, shown as "Run state" above the builder. */
export const WORKFLOW_RUN_STATES = ["idle", "running", "completed", "failed"] as const;
export type WorkflowRunState = (typeof WORKFLOW_RUN_STATES)[number];

/** A project role a workflow can be assigned to. */
export interface WorkflowRoleOption {
  id: string;
  name: string;
  description: string;
}

/** The phase a workflow lives in: its roles decide who sees the workflow. */
export interface WorkflowPhase {
  id: string;
  name: string;
  /** false: an older phase nobody has given roles yet, open to everyone who may read workflows. */
  roleRestricted: boolean;
  roles: WorkflowRoleOption[];
}

export interface WorkflowSummary {
  id: string;
  name: string;
  description: string;
  status: WorkflowStatus;
  /** "v3", from the backend's integer `version`. */
  version: string;
  /** No run statistics on the backend yet: null ("—"). */
  runCount: number | null;
  /** Governance text; not provided by the backend yet (""). */
  approvedScope: string;
  lastRunAt: string | null;
  /** Only for an older workflow in no phase: the roles that may see it; empty: everyone who may read workflows. */
  assignedRoles: WorkflowRoleOption[];
  /** null: the workflow is in no phase (older ones). */
  phase: WorkflowPhase | null;
}

export interface WorkflowStep {
  id: string;
  type: WorkflowStepType;
  title: string;
  /** Who or what performs the step, e.g. "PRD Analyst Agent" or "Jira · Create issues". */
  subtitle: string;
  runState: WorkflowStepRunState;
  /**
   * Concurrent workflows: two or more agents that run this step at the same time. An orchestration
   * step lists its participants and role agents here, so run views show every agent taking part.
   */
  parallelAgentIds: string[];
  /** The first workflow variable the step writes (the backend's `writes`); "" when none. */
  outputVariable: string;
  /** Condition steps: who decides and where each answer leads. */
  routing?: WorkflowRouting;
  branches?: WorkflowBranchDraft[];
}

/**
 * How a condition step decides: an agent answers with one of the branch labels (`agent`), or the
 * value of a workflow variable must equal a branch label (`variable`).
 */
export interface WorkflowRouting {
  mode: "agent" | "variable";
  /** `variable` mode: the variable whose value picks the branch. */
  variable: string;
}

/** One branch of a condition step. */
export interface WorkflowBranchDraft {
  /** The answer that takes this branch; ignored for the default branch. */
  label: string;
  /** Draft key of the step it leads to, or `END_BRANCH_TARGET` for the end of the workflow. */
  targetKey: string;
  /** Taken when no label matches. */
  isDefault: boolean;
  /** A branch back to an earlier step (a loop): how many times it may be taken, as typed. */
  maxIterations: string;
}

export interface WorkflowVersion {
  version: string;
  publishedAt: string;
  note: string;
}

/**
 * The stored definition. A save (`PUT`) replaces the whole workflow, so whatever the screens don't
 * edit is kept here and sent back.
 */
export interface WorkflowBackendDefinition {
  workflowTypeId: string;
  /** The key of the first step. */
  entryStepId: string | null;
  inputDefinitions: Record<string, unknown>;
  /** `maxTokens`, `maxCost`, `maxTurns`, `maxToolCalls`: the workflow's own limits. */
  budget: Record<string, unknown>;
  /** The steps and edges as stored. */
  steps: Record<string, unknown>[];
  edges: Record<string, unknown>[];
  /** The steps the builder shows, by key (`stepId`): agent and tool links, `reads`, `writes`. */
  stepsById: Record<string, Record<string, unknown>>;
}

/** An orchestration workflow's settings (Group Chat, Handoff, Magentic…), as the builder edits them. */
export interface OrchestrationSettings {
  /** The stored step's key; "" until saved. */
  stepKey: string;
  participants: OrchestrationParticipant[];
  /** Role field (e.g. `orchestratorAgentId`) -> agent id, as the workflow type names its roles. */
  roles: Record<string, string>;
  /** Limit field (e.g. `maxRounds`) -> the value as typed. */
  limits: Record<string, string>;
  /** Types with the `start_agent` feature: the participant that works first. */
  startAgentId: string;
  /** Types with the `handoff_routes` feature: who may hand off to whom (none = everyone). */
  handoffs: HandoffRoute[];
}

export interface OrchestrationParticipant {
  agentId: string;
  /** What this participant is responsible for (shown to whoever coordinates); may be "". */
  responsibility: string;
}

export interface HandoffRoute {
  from: string;
  to: string[];
  description: string;
}

export interface WorkflowDetail extends WorkflowSummary {
  /** The workflow's token limit (`maxTokens`); null when the backend did not send one. */
  maxTokens: number | null;
  steps: WorkflowStep[];
  runState: WorkflowRunState;
  /** 0–100, or null when unknown (always, until the backend reports run stats). */
  successRatePercent: number | null;
  versions: WorkflowVersion[];
  backendDefinition: WorkflowBackendDefinition;
  /** Orchestration workflows' settings; null for step-by-step (graph) workflows. */
  orchestration: OrchestrationSettings | null;
}

/**
 * A workflow type as the backend's registry describes it (`GET /projects/{id}/workflow-types`):
 * what the builder offers for it comes from these fields, never from its name.
 */
export interface WorkflowType {
  id: string;
  code: string;
  name: string;
  description: string;
  /** `graph`: steps and edges. `orchestration`: one team of agents run by a framework builder. */
  family: "graph" | "orchestration";
  /** False when the installed agent framework lacks this type's builder. */
  available: boolean;
  /** e.g. `parallel_agents`, `routing`, `loops`, `responsibilities`, `start_agent`, `handoff_routes`. */
  features: string[];
  /** Orchestration types: how many participants. */
  participants: { min: number } | null;
  /** Agents with a job of their own (orchestrator, manager…), each a definition field. */
  roles: WorkflowTypeRole[];
  /** Per-workflow limits, each capped by a system limit (`max` null: not configured). */
  limits: WorkflowTypeLimit[];
  /** Graph types: the range of a loop branch's maximum iterations. */
  loopIterations: { min: number; max: number | null } | null;
}

export interface WorkflowTypeRole {
  field: string;
  name: string;
  description: string;
}

export interface WorkflowTypeLimit {
  field: string;
  name: string;
  description: string;
  required: boolean;
  min: number;
  max: number | null;
}

/** Steps as edited in the builder; `id` is null for steps added but not yet saved. */
export interface WorkflowStepDraft {
  id: string | null;
  draftKey: string;
  type: WorkflowStepType;
  title: string;
  subtitle: string;
  /** Concurrent workflows: two or more agents ("" while unpicked) that run at the same time. */
  parallelAgentIds: string[];
  /** The variable that receives the step's reply; "" lets the backend use its default. */
  outputVariable: string;
  /**
   * "Reads from": the earlier steps (`draftKey`) or parallel agents (`draftKey#agentId`) whose
   * replies this step receives. Not set: automatic (the nearest earlier step that produces one).
   * Empty: nothing picked, so the step falls back to that previous step. See `workflowStepReads.ts`.
   */
  readsFrom?: string[];
  /** Condition steps: who decides and where each answer leads. */
  routing?: WorkflowRouting;
  branches?: WorkflowBranchDraft[];
}

export interface WorkflowValidationIssue {
  /** Draft key of the step the issue refers to, or null for workflow-level issues. */
  stepDraftKey: string | null;
  message: string;
}

export interface WorkflowValidationResult {
  isValid: boolean;
  issues: WorkflowValidationIssue[];
  /** Allowed, but worth knowing (warnings). */
  warnings: WorkflowValidationIssue[];
}

/** `WorkflowDryRunResponse`: what a run would do, without executing any step. */
export interface WorkflowDryRunResult extends WorkflowValidationResult {
  /** Step ids in the order the run would reach them. */
  plannedStepIds: string[];
}

/** The fields a workflow is created with, and that stay editable afterwards. */
export interface WorkflowNameFormValues {
  name: string;
  description: string;
}

/** The Details tab's editable fields. */
export interface WorkflowDetailsFormValues extends WorkflowNameFormValues {
  /** As typed. `CreateWorkflowRequest` has no token limit, so it is only set here. */
  maxTokens: string;
  assignedRoleIds: string[];
}

export interface CreateWorkflowFormValues extends WorkflowNameFormValues {
  /** A backend workflow type (replaces the design's templates). */
  workflowTypeId: string;
  /** The phase the workflow is created in; its roles decide who sees it. */
  phaseId: string;
}

export type CreateWorkflowFormField = keyof CreateWorkflowFormValues;
