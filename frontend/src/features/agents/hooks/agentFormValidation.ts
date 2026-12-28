import type { AgentFormField, AgentFormValues, AgentSaveMode } from "../types";

export type AgentFieldErrors = Partial<Record<AgentFormField, string>>;

export const AGENT_NAME_MAX_LENGTH = 80;

/** What an agent needs before it can be activated: every limit is the person's own, none is filled in for them. */
const REQUIRED_TO_CREATE: ReadonlyArray<readonly [AgentFormField, string]> = [
  ["maxTokens", "Enter the maximum output tokens."],
  ["maxRunTokens", "Enter the maximum tokens per run."],
  ["maxRunCost", "Enter the maximum cost per run."],
  ["maxTurns", "Enter the maximum model turns per run."],
  ["maxToolCalls", "Enter the maximum tool calls per run."],
  ["temperature", "Enter a temperature."],
];

interface ValidationContext {
  saveMode: AgentSaveMode;
  /** Names already used by other agents (case-insensitive). */
  existingNames: readonly string[];
}

/** Drafts only need a unique name; creating an agent needs a model and a skill too. UX only — the backend re-validates. */
export function validateAgentForm(
  formValues: AgentFormValues,
  { saveMode, existingNames }: ValidationContext,
): AgentFieldErrors {
  const fieldErrors: AgentFieldErrors = {};
  const trimmedName = formValues.name.trim();

  if (!trimmedName) {
    fieldErrors.name = "Enter an agent name.";
  } else if (
    existingNames.some((existingName) => existingName.toLowerCase() === trimmedName.toLowerCase())
  ) {
    fieldErrors.name = "An agent with this name already exists.";
  }

  if (formValues.maxTokens.trim() !== "") {
    const maxTokens = Number(formValues.maxTokens);
    if (!Number.isSafeInteger(maxTokens) || maxTokens < 1) {
      fieldErrors.maxTokens = "Enter a positive whole number of tokens.";
    }
  }

  if (saveMode === "create") {
    if (!formValues.llmConfigurationId)
      fieldErrors.llmConfigurationId = "Choose an LLM configuration.";
    if (!formValues.modelName.trim()) fieldErrors.modelName = "Enter the model name.";
    if (!formValues.skillId) fieldErrors.skillId = "Choose a skill.";
    REQUIRED_TO_CREATE.forEach(([field, message]) => {
      if (formValues[field].trim() === "" && !fieldErrors[field]) fieldErrors[field] = message;
    });
  }
  return fieldErrors;
}
