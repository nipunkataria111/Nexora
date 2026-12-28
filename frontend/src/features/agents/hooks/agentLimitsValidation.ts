import type { SystemLimitName, SystemLimits } from "../../systemLimits";
import type { AgentFormValues } from "../types";

export type LimitField =
  "maxTokens" | "maxRunTokens" | "maxRunCost" | "maxTurns" | "maxToolCalls" | "temperature";
export type AgentLimitErrors = Partial<Record<LimitField, string>>;

interface LimitRule {
  field: LimitField;
  /** The system limit this value may not go above. */
  systemLimit: SystemLimitName;
  /** Whole numbers only. */
  isInteger: boolean;
  /**
   * Whether this check also says what a valid number is. Output tokens and temperature are
   * checked for that against the model (`validateAgentRuntime`), so here only the system limit counts.
   */
  checksFormat: boolean;
}

const LIMIT_RULES: readonly LimitRule[] = [
  { field: "maxTokens", systemLimit: "maxOutputTokens", isInteger: true, checksFormat: false },
  { field: "maxRunTokens", systemLimit: "maxRunTokens", isInteger: true, checksFormat: true },
  { field: "maxRunCost", systemLimit: "maxRunCost", isInteger: false, checksFormat: true },
  { field: "maxTurns", systemLimit: "maxTurns", isInteger: true, checksFormat: true },
  { field: "maxToolCalls", systemLimit: "maxToolCalls", isInteger: true, checksFormat: true },
  { field: "temperature", systemLimit: "maxTemperature", isInteger: false, checksFormat: false },
];

/**
 * An agent's own limits against what the administrator allows. UX only: the backend refuses the same
 * values. A blank value is not an error here (an active agent needs one: `validateAgentForm`), and
 * a system limit nobody has set stops nothing here (runs are refused until it is set).
 */
export function validateAgentLimits(
  formValues: Pick<AgentFormValues, LimitField> | null,
  systemLimits: SystemLimits | null,
): AgentLimitErrors {
  const errors: AgentLimitErrors = {};
  if (!formValues) return errors;
  LIMIT_RULES.forEach(({ field, systemLimit, isInteger, checksFormat }) => {
    const typedText = formValues[field].trim();
    if (typedText === "") return;
    const value = Number(typedText);
    const isValid =
      Number.isFinite(value) && value > 0 && (!isInteger || Number.isSafeInteger(value));
    if (!isValid) {
      if (checksFormat) {
        errors[field] = isInteger ? "Enter a positive whole number." : "Enter a number above 0.";
      }
      return;
    }
    const limit = systemLimits?.[systemLimit] ?? null;
    if (limit !== null && value > limit) {
      errors[field] = `The system limit is ${limit.toLocaleString("en-US")}.`;
    }
  });
  return errors;
}
