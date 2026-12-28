import {
  addTokenUsage,
  summarizeActivity,
  type ActivityEvent,
  type AgentActivity,
  type TokenUsage,
} from "../liveActivity/runActivity";
import { getStepDisplayName } from "./runViewDisplay";
import type { RunStepStatus, RunView, RunViewStep } from "./runViewTypes";

/** One line of the execution card: a workflow step (or, without steps, an agent) and what is known of it. */
export interface ExecutionRow {
  id: string;
  /** "Tool", "Condition" or "Step" for a step no agent performs; empty for an agent step. */
  kindLabel: string;
  /** The agent(s), or the step's kind label. */
  name: string;
  /** The step's own title: the task it does. */
  description: string;
  status: RunStepStatus;
  isRetrying: boolean;
  model: string;
  usage: TokenUsage | null;
  durationMs: number | null;
  /** Why the step failed, or what it reported. */
  detail: string;
  /** Tool calls that failed in a step that went on regardless. */
  limitations: string[];
}

export interface ExecutionDetails {
  rows: ExecutionRow[];
  totalSteps: number;
  completedSteps: number;
  failedSteps: number;
  /** Steps the run ended without running (a stopped or cancelled run, or a branch not taken). */
  skippedSteps: number;
  /** Tokens the whole run reported; null when the backend reported none. */
  totalTokens: number | null;
}

const KIND_LABELS: Readonly<Record<string, string>> = {
  tool: "Tool",
  condition: "Condition",
  integration: "Integration",
  approval: "Approval",
  trigger: "Trigger",
};

function kindLabelOf(step: RunViewStep): string {
  if (step.agents.length > 0) return "";
  return (step.kind && KIND_LABELS[step.kind]) || "Step";
}

function statusOfAgent(agent: AgentActivity): RunStepStatus {
  switch (agent.status) {
    case "completed":
      return "completed";
    case "failed":
      return "failed";
    default:
      return "running";
  }
}

function sumUsage(agents: readonly AgentActivity[]): TokenUsage | null {
  return agents.reduce<TokenUsage | null>((sum, agent) => addTokenUsage(sum, agent.usage), null);
}

function describeLimitations(agents: readonly AgentActivity[]): string[] {
  return agents.flatMap((agent) =>
    agent.toolCalls
      .filter((call) => call.status === "failed")
      .map((call) => {
        const reason = call.detail ? `: ${call.detail}` : "";
        return `${call.toolName} failed${reason}`;
      }),
  );
}

function longestDuration(agents: readonly AgentActivity[]): number | null {
  const durations = agents.flatMap((agent) =>
    agent.durationMs === null ? [] : [agent.durationMs],
  );
  return durations.length > 0 ? Math.max(...durations) : null;
}

function rowFromStep(step: RunViewStep, agents: readonly AgentActivity[]): ExecutionRow {
  const kindLabel = kindLabelOf(step);
  return {
    id: step.id,
    kindLabel,
    name: kindLabel || getStepDisplayName(step),
    description: step.label,
    status: step.status,
    isRetrying: step.isRetrying === true,
    model: agents.find((agent) => agent.model)?.model ?? "",
    usage: sumUsage(agents),
    durationMs: step.durationMs ?? longestDuration(agents),
    detail: step.status === "failed" ? (agents.find((agent) => agent.detail)?.detail ?? "") : "",
    limitations: describeLimitations(agents),
  };
}

function rowFromAgent(agent: AgentActivity): ExecutionRow {
  return {
    id: agent.key,
    kindLabel: "",
    name: agent.agentName || agent.agentId || `Step ${agent.stepId}`.trim(),
    description: "",
    status: statusOfAgent(agent),
    isRetrying: false,
    model: agent.model,
    usage: agent.usage,
    durationMs: agent.durationMs,
    detail: agent.status === "failed" ? agent.detail : "",
    limitations: describeLimitations([agent]),
  };
}

/**
 * What the execution card shows: every workflow step in order, with the model, tokens and failures
 * the run's activity reports for it. A run whose steps are unknown shows the agents that acted.
 */
export function deriveExecutionDetails(
  view: RunView,
  events: readonly ActivityEvent[],
): ExecutionDetails {
  const summary = summarizeActivity(events);
  const hasSteps = view.stepsSource !== "loading" && view.steps.length > 0;
  const claimed = new Set<AgentActivity>();
  const rows: ExecutionRow[] = hasSteps
    ? view.steps.map((step) => {
        const stepAgents = summary.agents.filter(
          (agent) => !claimed.has(agent) && agent.stepId === step.id,
        );
        // An agent whose events name no step belongs to the step it performs.
        const namedAgents =
          stepAgents.length > 0
            ? stepAgents
            : summary.agents.filter(
                (agent) =>
                  !claimed.has(agent) &&
                  agent.stepId === "" &&
                  step.agents.some((stepAgent) => stepAgent.id === agent.agentId),
              );
        namedAgents.forEach((agent) => claimed.add(agent));
        return rowFromStep(step, namedAgents);
      })
    : summary.agents.map(rowFromAgent);

  const completedSteps = rows.filter((row) => row.status === "completed").length;
  const failedSteps = rows.filter((row) => row.status === "failed").length;
  const isOver =
    view.phase === "completed" || view.phase === "failed" || view.phase === "cancelled";
  return {
    rows,
    totalSteps: rows.length,
    completedSteps,
    failedSteps,
    skippedSteps: isOver ? rows.filter((row) => row.status === "queued").length : 0,
    totalTokens: summary.usage?.totalTokens ?? null,
  };
}

/** "950", "5.9k", "23k": tokens as the card shows them. */
export function formatCompactTokens(tokens: number): string {
  if (tokens < 1000) return String(tokens);
  const thousands = tokens / 1000;
  return `${thousands < 10 ? thousands.toFixed(1).replace(/\.0$/, "") : Math.round(thousands)}k`;
}
