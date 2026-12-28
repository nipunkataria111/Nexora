import { fetchAgents } from "../../agents";
import { fetchWorkflowDetail } from "../../workflows";
import type { RunDefinition } from "../runView/trackedRun";

/**
 * The steps and agents of a workflow, as the execution view needs them. Both come from the
 * project's own workflow and agent definitions, so any workflow renders. A failure to read the
 * agents still yields the steps (agents then show by id); a failure to read the workflow throws.
 */
export async function loadRunDefinition(
  projectId: string,
  workflowId: string,
): Promise<RunDefinition> {
  const [workflow, agentSummaries] = await Promise.all([
    fetchWorkflowDetail(projectId, workflowId),
    fetchAgents(projectId).catch(() => []),
  ]);
  return {
    steps: workflow.steps.map((step) => ({
      id: step.id,
      label: step.title,
      // Only agent steps and agent teams are performed by agents; a tool step's subtitle is a
      // tool, not an agent. A team lists every agent taking part (participants and role agents).
      agentIds:
        step.type !== "agent" && step.type !== "orchestration"
          ? []
          : step.parallelAgentIds.length > 0
            ? step.parallelAgentIds
            : step.subtitle
              ? [step.subtitle]
              : [],
      outputVariable: step.outputVariable,
      kind: step.type,
    })),
    maxTokens: workflow.maxTokens,
    agents: agentSummaries.map((agent) => ({
      id: agent.id,
      name: agent.name,
      description: agent.description,
    })),
  };
}
