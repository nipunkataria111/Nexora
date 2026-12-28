import type { WorkflowDefinition, WorkflowIntent, WorkspaceAgent } from "../types";

function coversExactly(workflow: WorkflowDefinition, intents: readonly WorkflowIntent[]): boolean {
  return (
    workflow.intents.length === intents.length &&
    intents.every((intent) => workflow.intents.includes(intent))
  );
}

function uniqueValues<Value>(values: readonly Value[]): Value[] {
  return values.filter((value, valueIndex) => values.indexOf(value) === valueIndex);
}

/** Chains single-task workflows into one run, in the order of `parts`. */
function combineWorkflows(parts: readonly WorkflowDefinition[]): WorkflowDefinition {
  const names = parts.map((part) => part.name);
  const intents = parts.flatMap((part) => part.intents);
  const agents: WorkspaceAgent[] = [];
  for (const part of parts) {
    for (const agent of part.agents) {
      if (!agents.some((existingAgent) => existingAgent.id === agent.id)) agents.push(agent);
    }
  }

  return {
    id: `workflow-combined-${intents.join("+")}`,
    name: names.join(" + "),
    description: `Runs ${names.join(", ")} one after another in a single run.`,
    intents,
    agents,
    steps: parts.flatMap((part) => part.steps),
    outputs: {
      title: `All ${parts.length} tasks complete`,
      summary: parts.map((part) => part.outputs.summary).join(" "),
      metrics: parts.flatMap((part) => part.outputs.metrics),
      attention: parts.flatMap((part) => part.outputs.attention),
      deliverables: parts.flatMap((part) => part.outputs.deliverables),
      followUpIntents: uniqueValues(parts.flatMap((part) => part.outputs.followUpIntents)).filter(
        (followUpIntent) => !intents.includes(followUpIntent),
      ),
    },
  };
}

/**
 * Picks the workflow that fulfils `intents`: a catalog workflow built for exactly that
 * combination if one exists, otherwise the single-task workflows chained in intent order.
 * Returns null when the catalog cannot fulfil every intent.
 */
export function resolveWorkflowForIntents(
  intents: readonly WorkflowIntent[],
  catalog: readonly WorkflowDefinition[],
): WorkflowDefinition | null {
  if (intents.length === 0) return null;

  const exactWorkflow = catalog.find((workflow) => coversExactly(workflow, intents));
  if (exactWorkflow) return exactWorkflow;

  const parts: WorkflowDefinition[] = [];
  for (const intent of intents) {
    const singleTaskWorkflow = catalog.find((workflow) => coversExactly(workflow, [intent]));
    if (!singleTaskWorkflow) return null;
    parts.push(singleTaskWorkflow);
  }
  return parts.length === 1 ? parts[0] : combineWorkflows(parts);
}
