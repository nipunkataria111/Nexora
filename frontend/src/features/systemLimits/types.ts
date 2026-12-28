export const SYSTEM_LIMIT_NAMES = [
  "maxOutputTokens",
  "maxRunTokens",
  "maxRunCost",
  "maxTurns",
  "maxToolCalls",
  "maxConcurrentRuns",
  "maxTemperature",
  "maxOrchestrationRounds",
  "maxLoopIterations",
] as const;

export type SystemLimitName = (typeof SYSTEM_LIMIT_NAMES)[number];

/**
 * The system safety ceilings (`GET /system-limits`): the most any agent or run may use. Each value
 * is set by an administrator. A limit nobody has set is `null`, and runs are refused until it is.
 */
export type SystemLimits = Record<SystemLimitName, number | null>;

/** Saved agents or projects holding a value above a limit that was just saved. */
export interface LimitWarning {
  limit: SystemLimitName;
  kind: "agents" | "projects";
  count: number;
}

export interface SavedSystemLimits {
  limits: SystemLimits;
  warnings: LimitWarning[];
}
