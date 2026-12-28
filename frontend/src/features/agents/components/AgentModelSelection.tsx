import { Button } from "../../../components/Button";
import { FormField } from "../../../components/FormField";
import { OptionSelect, type RichOption } from "../../../components/OptionSelect";
import { SearchableSelect } from "../../../components/SearchableSelect";
import styles from "./AgentRuntimeSections.module.scss";

interface AgentModelSelectionProps {
  configurationId: string;
  modelId: string;
  providerOptions: readonly RichOption[];
  modelOptions: readonly RichOption[];
  hasProviderLoadFailed: boolean;
  modelsEmptyMessage: string;
  haveModelsFailed: boolean;
  /** Why the chosen model's context capacity couldn't be discovered; "" when it was. */
  capacityProblem: string;
  warnings: readonly string[];
  errors: { llmConfigurationId?: string; modelName?: string };
  onProviderChange: (configurationId: string) => void;
  onModelChange: (modelId: string) => void;
  onRetry: () => void;
}

/** Which provider connection and model the agent uses. */
export function AgentModelSelection({
  configurationId,
  modelId,
  providerOptions,
  modelOptions,
  hasProviderLoadFailed,
  modelsEmptyMessage,
  haveModelsFailed,
  capacityProblem,
  warnings,
  errors,
  onProviderChange,
  onModelChange,
  onRetry,
}: AgentModelSelectionProps) {
  return (
    <>
      <FormField
        label="Provider"
        isRequired
        helperText="Connections configured in LLM Configuration."
        errorMessage={errors.llmConfigurationId}
      >
        {(controlProps) => (
          <OptionSelect
            {...controlProps}
            options={providerOptions}
            value={configurationId}
            placeholder="Select a provider"
            emptyMessage={
              hasProviderLoadFailed
                ? "Couldn't load providers. Refresh to try again."
                : "No providers yet. Add one in LLM Configuration."
            }
            onValueChange={onProviderChange}
          />
        )}
      </FormField>
      <FormField
        label="Model name"
        isRequired
        helperText={configurationId ? "Type to search." : "Choose a provider first."}
        errorMessage={errors.modelName}
      >
        {(controlProps) => (
          <SearchableSelect
            {...controlProps}
            options={modelOptions}
            value={modelId}
            placeholder="Search models"
            emptyMessage={modelsEmptyMessage}
            disabled={!configurationId}
            onValueChange={onModelChange}
          />
        )}
      </FormField>
      {haveModelsFailed && (
        <div className={styles.fullWidth} role="alert">
          {modelsEmptyMessage}{" "}
          <Button size="sm" variant="ghost" leadingIcon="rotate-ccw" onClick={onRetry}>
            Try again
          </Button>
        </div>
      )}
      {capacityProblem && (
        <div className={styles.fullWidth} role="alert">
          Context window capacity unavailable. {capacityProblem} Set a context window budget under
          Agent Limits; it can&apos;t be verified.
        </div>
      )}
      {warnings.length > 0 && (
        <div className={styles.fullWidth} role="status" aria-label="Model warnings">
          <ul className={styles.warnings}>
            {warnings.map((warning) => (
              <li key={warning}>{warning}</li>
            ))}
          </ul>
        </div>
      )}
    </>
  );
}
