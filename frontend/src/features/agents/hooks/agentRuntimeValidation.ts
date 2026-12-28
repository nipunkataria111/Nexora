import type { AgentFormValues } from "../types";

export type RuntimeField = "contextTokens" | "maxTokens" | "temperature" | "topP";
export type RuntimeFieldErrors = Partial<Record<RuntimeField, string>>;

function readNumber(text: string): number | null {
  const trimmed = text.trim();
  return trimmed === "" ? null : Number(trimmed);
}

/**
 * The agent's runtime values checked against the model's discovered context capacity (null while
 * unknown). UX only: the backend validates the same rules.
 */
export function validateAgentRuntime(
  formValues: Pick<AgentFormValues, RuntimeField>,
  capacity: number | null,
): RuntimeFieldErrors {
  const errors: RuntimeFieldErrors = {};
  const context = readNumber(formValues.contextTokens);
  const output = readNumber(formValues.maxTokens);
  const temperature = readNumber(formValues.temperature);
  const topP = readNumber(formValues.topP);

  if (context !== null && (!Number.isSafeInteger(context) || context < 1)) {
    errors.contextTokens = "Enter a positive whole number of tokens.";
  } else if (context !== null && capacity !== null && context > capacity) {
    errors.contextTokens = `The model's context capacity is ${capacity.toLocaleString("en-US")} tokens.`;
  }

  if (output !== null && (!Number.isSafeInteger(output) || output < 1)) {
    errors.maxTokens = "Enter a positive whole number of tokens.";
  } else if (output !== null && context !== null && !errors.contextTokens && output >= context) {
    errors.maxTokens = "Must be below the context budget, which also holds the prompt.";
  }

  if (temperature !== null && (!Number.isFinite(temperature) || temperature < 0)) {
    errors.temperature = "Enter a temperature of 0 or more.";
  }
  if (topP !== null && (!Number.isFinite(topP) || topP < 0 || topP > 1)) {
    errors.topP = "Enter a value between 0 and 1.";
  }
  return errors;
}
