import type { SystemLimitName } from "./types";

export interface SystemLimitField {
  name: SystemLimitName;
  label: string;
  helperText: string;
  /** Whole numbers only, or any decimal number. */
  kind: "integer" | "decimal";
  /** 0 is a valid value (a temperature of 0); for every other limit it is not. */
  allowsZero: boolean;
  /** What stays refused while it is not set: every run (default), or publishing the workflows that use it. */
  unsetBlocks?: "runs" | "workflows";
}

/** What each system limit is and where it applies. The values themselves are never in the code. */
export const SYSTEM_LIMIT_FIELDS: readonly SystemLimitField[] = [
  {
    name: "maxOutputTokens",
    label: "Maximum output tokens",
    helperText: "The most tokens one model response may hold. No agent may set a higher limit.",
    kind: "integer",
    allowsZero: false,
  },
  {
    name: "maxRunTokens",
    label: "Maximum tokens per run",
    helperText:
      "Input and output tokens together for one run. It must hold at least one full response.",
    kind: "integer",
    allowsZero: false,
  },
  {
    name: "maxRunCost",
    label: "Maximum cost per run",
    helperText: "In the currency of the model prices recorded under LLM Configuration.",
    kind: "decimal",
    allowsZero: false,
  },
  {
    name: "maxTurns",
    label: "Maximum model turns per run",
    helperText: "How many times a run may call the model.",
    kind: "integer",
    allowsZero: false,
  },
  {
    name: "maxToolCalls",
    label: "Maximum tool calls per run",
    helperText: "How many tool calls a run may make, questions to a person included.",
    kind: "integer",
    allowsZero: false,
  },
  {
    name: "maxConcurrentRuns",
    label: "Maximum simultaneous runs",
    helperText: "How many runs may be in progress at the same time.",
    kind: "integer",
    allowsZero: false,
  },
  {
    name: "maxTemperature",
    label: "Maximum temperature",
    helperText:
      "The highest sampling temperature an agent may use. A model's own range still applies.",
    kind: "decimal",
    allowsZero: true,
  },
  {
    name: "maxOrchestrationRounds",
    label: "Maximum orchestration rounds",
    helperText:
      "The highest round, handoff or re-plan limit a Group Chat, Handoff or Magentic workflow may set.",
    kind: "integer",
    allowsZero: false,
    unsetBlocks: "workflows",
  },
  {
    name: "maxLoopIterations",
    label: "Maximum loop iterations",
    helperText:
      "The most times a workflow's loop branch may repeat. No workflow may set a higher limit.",
    kind: "integer",
    allowsZero: false,
    unsetBlocks: "workflows",
  },
];

/** The field of a limit, for its label and wording. */
export function findLimitField(name: SystemLimitName): SystemLimitField {
  const field = SYSTEM_LIMIT_FIELDS.find((candidate) => candidate.name === name);
  if (!field) throw new Error(`Unknown system limit: ${name}`);
  return field;
}
