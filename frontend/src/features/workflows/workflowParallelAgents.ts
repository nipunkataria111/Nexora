import type { WorkflowStepDraft, WorkflowType } from "./types";

/**
 * Concurrent workflows run several agents at the same time inside one agent step: the backend's
 * `parallelAgentIds` (with `agentId: null`), sharing the step's objective. A step with one agent
 * uses `agentId` (the draft's `subtitle`), and its `parallelAgentIds` stays empty.
 * See docs/backend-api-gap-analysis.md §3.3.
 */

type StepAgents = Pick<WorkflowStepDraft, "subtitle" | "parallelAgentIds">;

/** Only workflow types the backend says can run agents in parallel (`parallel_agents`). */
export function isConcurrentWorkflowType(workflowType: WorkflowType | null | undefined): boolean {
  return Boolean(workflowType?.features.includes("parallel_agents"));
}

export function isParallelStep(step: StepAgents): boolean {
  return step.parallelAgentIds.length > 1;
}

/** The step's agents in order; "" is an agent not picked yet. */
export function getStepAgentIds(step: StepAgents): string[] {
  return isParallelStep(step) ? step.parallelAgentIds : [step.subtitle];
}

/** Two or more agents run in parallel; a single agent is the step's own agent. */
export function withAgentIds<TStep extends StepAgents>(
  step: TStep,
  agentIds: readonly string[],
): TStep {
  return agentIds.length > 1
    ? { ...step, subtitle: "", parallelAgentIds: [...agentIds] }
    : { ...step, subtitle: agentIds[0] ?? "", parallelAgentIds: [] };
}
