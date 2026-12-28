import { useEffect, useId, useState, type ReactNode } from "react";
import { FormField } from "../../../components/FormField";
import { TextInput } from "../../../components/TextInput";
import type { SystemLimitName, SystemLimits } from "../../systemLimits";
import type { AgentFieldErrors } from "../hooks/agentFormValidation";
import type { ModelContext } from "../hooks/useLlmModels";
import type { AgentFormField, AgentFormValues } from "../types";
import styles from "./AgentRuntimeSections.module.scss";

interface AgentRuntimeSectionProps {
  formValues: AgentFormValues;
  fieldErrors: AgentFieldErrors;
  modelContext: ModelContext;
  /** The provider uses the budget as its runtime context window (Ollama), so it is required. */
  requiresContextBudget: boolean;
  /** What the administrator allows; null while it is unknown (not loaded, or not readable). */
  systemLimits: SystemLimits | null;
  onChange: (field: AgentFormField, value: string) => void;
  /** The provider and model selection, shown above the limits. */
  children?: ReactNode;
}

/** The system limit of a value, in words; nothing while the limits are unknown. */
function describeSystemLimit(systemLimits: SystemLimits | null, name: SystemLimitName): string {
  if (!systemLimits) return "";
  const limit = systemLimits[name];
  return limit === null
    ? "No system limit is set yet: runs are refused until an administrator sets one."
    : `System limit: ${limit.toLocaleString("en-US")}.`;
}

/** The highest value that is allowed, from the limits that are known; "" when none is. */
function describeAllowedMaximum(...limits: Array<number | null | undefined>): string {
  const known = limits.filter((limit): limit is number => typeof limit === "number");
  return known.length > 0 ? `Up to ${Math.min(...known)}` : "";
}

const LIMIT_FIELDS: readonly AgentFormField[] = [
  "contextTokens",
  "maxTokens",
  "maxRunTokens",
  "maxRunCost",
  "maxTurns",
  "maxToolCalls",
  "temperature",
  "topP",
];

/** The model selection and, collapsed by default, this agent's OWN runtime limits. */
export function AgentRuntimeSection({
  formValues,
  fieldErrors,
  modelContext,
  requiresContextBudget,
  systemLimits,
  onChange,
  children,
}: AgentRuntimeSectionProps) {
  const [isOpen, setIsOpen] = useState(false);
  const limitsId = useId();
  // A problem in a hidden field would be invisible, so it opens the section.
  const hasLimitError = LIMIT_FIELDS.some((field) => Boolean(fieldErrors[field]));
  useEffect(() => {
    if (hasLimitError) setIsOpen(true);
  }, [hasLimitError]);
  const capacity = modelContext.status === "ready" ? modelContext.contextTokens : null;
  const contextHelp = [
    "The most this agent may use in one model call: instructions, history, context, tool schemas and the response.",
    modelContext.status === "loading" ? "Discovering the model's capacity…" : "",
    capacity !== null ? `Model capacity: ${capacity.toLocaleString("en-US")}.` : "",
    modelContext.status === "unavailable" ? "Model capacity unavailable." : "",
  ]
    .filter(Boolean)
    .join(" ");
  return (
    <section className={styles.runtime} aria-label="Agent runtime configuration">
      <header className={`${styles.panelHeader} ${styles.fullWidth}`}>
        <h2>Agent runtime configuration</h2>
        <p>Which model this agent uses.</p>
      </header>
      {children}
      <div className={`${styles.fullWidth} ${styles.divided}`}>
        <button
          type="button"
          className={styles.disclosure}
          aria-expanded={isOpen}
          aria-controls={limitsId}
          onClick={() => setIsOpen((open) => !open)}
        >
          Agent Limits <span aria-hidden="true">{isOpen ? "▲" : "▼"}</span>
        </button>
        <p className={styles.disclosureHint}>
          Configure token, cost and execution limits for this agent.
        </p>
      </div>
      <div id={limitsId} className={styles.limits} hidden={!isOpen}>
        <FormField
          label="Context window budget"
          isRequired={requiresContextBudget}
          helperText={contextHelp}
          errorMessage={fieldErrors.contextTokens}
        >
          {(controlProps) => (
            <TextInput
              {...controlProps}
              type="number"
              min={1}
              step={1}
              placeholder={capacity !== null ? `Up to ${capacity}` : ""}
              value={formValues.contextTokens}
              onChange={(event) => onChange("contextTokens", event.target.value)}
            />
          )}
        </FormField>
        <FormField
          label="Maximum output tokens"
          helperText={[
            "Longest response this agent may generate.",
            describeSystemLimit(systemLimits, "maxOutputTokens"),
          ]
            .filter(Boolean)
            .join(" ")}
          errorMessage={fieldErrors.maxTokens}
        >
          {(controlProps) => (
            <TextInput
              {...controlProps}
              type="number"
              min={1}
              step={1}
              placeholder={describeAllowedMaximum(systemLimits?.maxOutputTokens)}
              value={formValues.maxTokens}
              onChange={(event) => onChange("maxTokens", event.target.value)}
            />
          )}
        </FormField>
        <FormField
          label="Maximum tokens per run"
          helperText={`Input and output tokens together that one run of this agent may use. ${describeSystemLimit(systemLimits, "maxRunTokens")}`}
          errorMessage={fieldErrors.maxRunTokens}
        >
          {(controlProps) => (
            <TextInput
              {...controlProps}
              type="number"
              min={1}
              step={1}
              placeholder={describeAllowedMaximum(systemLimits?.maxRunTokens)}
              value={formValues.maxRunTokens}
              onChange={(event) => onChange("maxRunTokens", event.target.value)}
            />
          )}
        </FormField>
        <FormField
          label="Maximum cost per run"
          helperText={`Stored with the agent. Model prices aren't kept, so this limit isn't enforced. ${describeSystemLimit(systemLimits, "maxRunCost")}`}
          errorMessage={fieldErrors.maxRunCost}
        >
          {(controlProps) => (
            <TextInput
              {...controlProps}
              type="number"
              min={0}
              step="any"
              placeholder={describeAllowedMaximum(systemLimits?.maxRunCost)}
              value={formValues.maxRunCost}
              onChange={(event) => onChange("maxRunCost", event.target.value)}
            />
          )}
        </FormField>
        <FormField
          label="Maximum model turns per run"
          helperText={`How many times one run of this agent may call the model. ${describeSystemLimit(systemLimits, "maxTurns")}`}
          errorMessage={fieldErrors.maxTurns}
        >
          {(controlProps) => (
            <TextInput
              {...controlProps}
              type="number"
              min={1}
              step={1}
              placeholder={describeAllowedMaximum(systemLimits?.maxTurns)}
              value={formValues.maxTurns}
              onChange={(event) => onChange("maxTurns", event.target.value)}
            />
          )}
        </FormField>
        <FormField
          label="Maximum tool calls per run"
          helperText={`How many tool calls one run of this agent may make; questions to a person count too. ${describeSystemLimit(systemLimits, "maxToolCalls")}`}
          errorMessage={fieldErrors.maxToolCalls}
        >
          {(controlProps) => (
            <TextInput
              {...controlProps}
              type="number"
              min={1}
              step={1}
              placeholder={describeAllowedMaximum(systemLimits?.maxToolCalls)}
              value={formValues.maxToolCalls}
              onChange={(event) => onChange("maxToolCalls", event.target.value)}
            />
          )}
        </FormField>
        <FormField
          label="Temperature"
          helperText={`Higher is more varied, lower more deterministic. ${describeSystemLimit(systemLimits, "maxTemperature")}`}
          errorMessage={fieldErrors.temperature}
        >
          {(controlProps) => (
            <TextInput
              {...controlProps}
              type="number"
              min={0}
              step={0.05}
              placeholder={describeAllowedMaximum(systemLimits?.maxTemperature)}
              value={formValues.temperature}
              onChange={(event) => onChange("temperature", event.target.value)}
            />
          )}
        </FormField>
        <FormField
          label="Top P"
          helperText="Optional nucleus sampling, 0 – 1. Blank uses the provider's default."
          errorMessage={fieldErrors.topP}
        >
          {(controlProps) => (
            <TextInput
              {...controlProps}
              type="number"
              min={0}
              max={1}
              step={0.05}
              placeholder="Provider default"
              value={formValues.topP}
              onChange={(event) => onChange("topP", event.target.value)}
            />
          )}
        </FormField>
      </div>
    </section>
  );
}
