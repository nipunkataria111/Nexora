import type { FormEvent } from "react";
import { Button } from "../../../components/Button";
import { Checkbox } from "../../../components/Checkbox";
import { FormField } from "../../../components/FormField";
import { Modal } from "../../../components/Modal";
import { OptionSelect } from "../../../components/OptionSelect";
import { PasswordInput } from "../../../components/PasswordInput";
import { StatusMessage } from "../../../components/StatusMessage";
import { TextInput } from "../../../components/TextInput";
import {
  MAX_HEADER_LENGTH,
  MAX_NAME_LENGTH,
  MAX_REQUEST_TIMEOUT_SECONDS,
  MIN_API_KEY_LENGTH,
} from "../hooks/llmConfigurationValidation";
import { useLlmConfigurationDetail } from "../hooks/useLlmConfigurationDetail";
import { useLlmConfigurationForm } from "../hooks/useLlmConfigurationForm";
import type { LlmConfigurationDetail } from "../types";
import styles from "./LlmConfigurationFormModal.module.scss";

const FORM_ID = "llm-configuration-form";
const SECURITY_NOTE =
  "API credentials are encrypted at rest and never displayed after saving. Rotate keys regularly.";
const HOSTING_LABELS = {
  cloud: "Cloud",
  self_hosted: "Self-hosted",
  cloud_or_self_hosted: "Cloud or self-hosted",
} as const;
/** "localhost" is resolved by the Nexus server, not by the browser. */
const SELF_HOSTED_NOTE =
  "The Nexus server connects to this address, not your browser. http://localhost:11434 only works when Ollama runs on the same machine as the Nexus backend. From Docker use the host's name (e.g. http://host.docker.internal:11434); in Azure use a private endpoint. An operator must list any non-local address in EGRESS_MODEL_PRIVATE_ENDPOINTS.";

interface LlmConfigurationFormProps {
  existingDetail: LlmConfigurationDetail | null;
  onClose: () => void;
}

function LlmConfigurationForm({ existingDetail, onClose }: LlmConfigurationFormProps) {
  const {
    formValues,
    fieldErrors,
    isEditing,
    isSaving,
    isTesting,
    providers,
    providersFailed,
    selectedProvider,
    updateField,
    chooseProvider,
    submitForm,
    testConnection,
  } = useLlmConfigurationForm({ existingDetail, onSaved: onClose });
  const isKeyOptional = selectedProvider?.auth === "optional";
  const showsKeyFields = !isKeyOptional || formValues.requiresAuth;
  const isSelfHosted = selectedProvider?.hosting === "self_hosted";
  const providerOptions = providers.map((provider) => ({
    value: provider.key,
    label: provider.displayName,
    description: [
      HOSTING_LABELS[provider.hosting],
      provider.auth === "optional" ? "API key optional" : "API key required",
    ].join(" · "),
  }));

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void submitForm();
  }

  const isBusy = isSaving || isTesting;

  return (
    <Modal
      title={isEditing ? "Edit LLM Configuration" : "Add LLM Configuration"}
      subtitle={
        isEditing
          ? "Update how this provider connects."
          : "Connect a language model provider. Choose its models on each agent."
      }
      closeLabel="Close"
      onClose={onClose}
      footerStart={
        <Button variant="secondary" onClick={onClose} disabled={isSaving}>
          Cancel
        </Button>
      }
      footerEnd={
        <>
          <Button
            variant="secondary"
            leadingIcon="plug"
            onClick={() => void testConnection()}
            isLoading={isTesting}
            disabled={isSaving}
          >
            Test Connection
          </Button>
          <Button
            type="submit"
            form={FORM_ID}
            variant="primary"
            isLoading={isSaving}
            disabled={isBusy}
          >
            Save Configuration
          </Button>
        </>
      }
    >
      <form id={FORM_ID} className={styles.form} onSubmit={handleSubmit} noValidate>
        <FormField label="Name" isRequired errorMessage={fieldErrors.name}>
          {(controlProps) => (
            <TextInput
              {...controlProps}
              placeholder="e.g. Azure OpenAI – East US"
              maxLength={MAX_NAME_LENGTH}
              autoComplete="off"
              value={formValues.name}
              onChange={(event) => updateField("name", event.target.value)}
            />
          )}
        </FormField>

        <FormField
          label="Provider"
          isRequired
          helperText={
            isEditing
              ? "A configuration's provider can't be changed."
              : selectedProvider
                ? `${HOSTING_LABELS[selectedProvider.hosting]} provider.`
                : undefined
          }
          errorMessage={fieldErrors.provider}
        >
          {(controlProps) =>
            isEditing ? (
              <TextInput
                {...controlProps}
                value={
                  selectedProvider?.displayName ?? existingDetail?.provider ?? formValues.provider
                }
                readOnly
              />
            ) : (
              <OptionSelect
                {...controlProps}
                options={providerOptions}
                value={formValues.provider}
                placeholder="Select a provider"
                emptyMessage={
                  providersFailed
                    ? "Couldn't load the provider list. Close and try again."
                    : "Loading providers…"
                }
                onValueChange={chooseProvider}
              />
            )
          }
        </FormField>

        <FormField
          label="API Endpoint"
          isRequired
          helperText={isSelfHosted ? SELF_HOSTED_NOTE : undefined}
          errorMessage={fieldErrors.endpoint}
        >
          {(controlProps) => (
            <TextInput
              {...controlProps}
              type="url"
              inputMode="url"
              placeholder={
                selectedProvider?.defaultBaseUrl ?? "https://your-resource.openai.azure.com"
              }
              value={formValues.endpoint}
              onChange={(event) => updateField("endpoint", event.target.value)}
            />
          )}
        </FormField>

        {isKeyOptional && (
          <Checkbox
            label="Requires authentication"
            description="Turn on for an Ollama behind an authenticating reverse proxy or a hosted Ollama. The key is sent as a Bearer token. Turning it off removes a saved key."
            checked={formValues.requiresAuth}
            onCheckedChange={(isChecked) => updateField("requiresAuth", isChecked)}
          />
        )}

        {isSelfHosted && (
          <FormField
            label="Request timeout (seconds)"
            helperText="Optional. Local models can be slow, especially on the first request while the model loads. The server caps this value."
            errorMessage={fieldErrors.requestTimeoutSeconds}
          >
            {(controlProps) => (
              <TextInput
                {...controlProps}
                type="number"
                min={1}
                max={MAX_REQUEST_TIMEOUT_SECONDS}
                step={1}
                placeholder="Server default"
                value={formValues.requestTimeoutSeconds}
                onChange={(event) => updateField("requestTimeoutSeconds", event.target.value)}
              />
            )}
          </FormField>
        )}

        {showsKeyFields && (
          <div className={styles.twoColumns}>
            <FormField
              label="API Key Header"
              helperText="Optional, e.g. api-key. Leave blank for the default."
              errorMessage={fieldErrors.apiKeyHeader}
            >
              {(controlProps) => (
                <TextInput
                  {...controlProps}
                  placeholder="Authorization"
                  maxLength={MAX_HEADER_LENGTH}
                  autoComplete="off"
                  spellCheck={false}
                  value={formValues.apiKeyHeader}
                  onChange={(event) => updateField("apiKeyHeader", event.target.value)}
                />
              )}
            </FormField>
            <FormField
              label="API Key Prefix"
              helperText="Leave blank for none, or type one such as Bearer."
              errorMessage={fieldErrors.apiKeyPrefix}
            >
              {(controlProps) => (
                <TextInput
                  {...controlProps}
                  placeholder="None"
                  maxLength={MAX_HEADER_LENGTH}
                  autoComplete="off"
                  spellCheck={false}
                  value={formValues.apiKeyPrefix}
                  onChange={(event) => updateField("apiKeyPrefix", event.target.value)}
                />
              )}
            </FormField>
          </div>
        )}

        {showsKeyFields && (
          <FormField
            label="API key"
            isRequired={!isEditing}
            securityNote={SECURITY_NOTE}
            helperText={
              isEditing && existingDetail
                ? existingDetail.maskedApiKey
                  ? "An API key is saved. Leave blank to keep it."
                  : "No API key is saved yet."
                : undefined
            }
            errorMessage={fieldErrors.apiKey}
          >
            {(controlProps) => (
              <PasswordInput
                {...controlProps}
                placeholder={
                  isEditing
                    ? "Paste a new key to replace it"
                    : `Paste your key (${MIN_API_KEY_LENGTH}+ characters)`
                }
                value={formValues.apiKey}
                revealLabel="Show typed key"
                concealLabel="Hide typed key"
                onChange={(event) => updateField("apiKey", event.target.value)}
              />
            )}
          </FormField>
        )}
      </form>
    </Modal>
  );
}

function EditLlmConfigurationForm({
  configurationId,
  onClose,
}: {
  configurationId: string;
  onClose: () => void;
}) {
  const { detail, isLoading, error, reload } = useLlmConfigurationDetail(configurationId);

  if (detail) return <LlmConfigurationForm existingDetail={detail} onClose={onClose} />;

  return (
    <Modal title="Edit LLM Configuration" closeLabel="Close" onClose={onClose}>
      {isLoading ? (
        <StatusMessage tone="loading" message="Loading configuration…" />
      ) : (
        <StatusMessage
          tone="error"
          message={error?.message ?? "We couldn't load this configuration."}
          retryLabel="Try again"
          onRetry={reload}
        />
      )}
    </Modal>
  );
}

interface LlmConfigurationFormModalProps {
  /** `null` opens the create form; an id opens the edit form for that configuration. */
  configurationId: string | null;
  onClose: () => void;
}

export function LlmConfigurationFormModal({
  configurationId,
  onClose,
}: LlmConfigurationFormModalProps) {
  return configurationId ? (
    <EditLlmConfigurationForm configurationId={configurationId} onClose={onClose} />
  ) : (
    <LlmConfigurationForm existingDetail={null} onClose={onClose} />
  );
}
