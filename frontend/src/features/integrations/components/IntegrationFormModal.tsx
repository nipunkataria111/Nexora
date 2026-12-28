import { useId, type FormEvent } from "react";
import { Button } from "../../../components/Button";
import { Checkbox } from "../../../components/Checkbox";
import { FormField } from "../../../components/FormField";
import { Modal } from "../../../components/Modal";
import { SelectInput } from "../../../components/SelectInput";
import { TextInput } from "../../../components/TextInput";
import { MICROSOFT_SIGN_IN } from "../api/integrationsApi";
import { useIntegrationForm } from "../hooks/useIntegrationForm";
import type { Integration, IntegrationDescriptor } from "../types";
import styles from "./IntegrationFormModal.module.scss";

interface IntegrationFormModalProps {
  /** The integration being edited; null to add one. */
  existing: Integration | null;
  descriptor: IntegrationDescriptor;
  onSaved: (saved: Integration) => void;
  onClose: () => void;
}

export function IntegrationFormModal({
  existing,
  descriptor,
  onSaved,
  onClose,
}: IntegrationFormModalProps) {
  const formId = useId();
  const { values, fieldErrors, formError, isSaving, updateField, submit } = useIntegrationForm(
    existing,
    descriptor,
    onSaved,
  );
  const authType = descriptor.authTypes.find((option) => option.type === values.authType);

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    submit();
  }

  return (
    <Modal
      title={existing ? "Edit integration" : "Add integration"}
      subtitle={
        existing
          ? "Changing the address suspends the tools until they are synchronised and activated again. A stored credential is removed when it no longer applies."
          : "An MCP server reached over Streamable HTTP."
      }
      closeLabel="Close"
      onClose={onClose}
      footerEnd={
        <>
          <Button onClick={onClose} disabled={isSaving}>
            Cancel
          </Button>
          <Button type="submit" form={formId} variant="primary" isLoading={isSaving}>
            Save integration
          </Button>
        </>
      }
    >
      <form id={formId} className={styles.form} onSubmit={handleSubmit} noValidate>
        {formError && (
          <p className={styles.formError} role="alert">
            {formError}
          </p>
        )}
        <FormField label="Name" isRequired errorMessage={fieldErrors.name}>
          {(controlProps) => (
            <TextInput
              {...controlProps}
              value={values.name}
              onChange={(event) => updateField("name", event.target.value)}
            />
          )}
        </FormField>
        <FormField label="Server URL" isRequired errorMessage={fieldErrors.url}>
          {(controlProps) => (
            <TextInput
              {...controlProps}
              type="url"
              placeholder="https://…"
              value={values.url}
              onChange={(event) => updateField("url", event.target.value)}
            />
          )}
        </FormField>
        <FormField
          label="Authentication"
          isRequired
          helperText={authType?.description}
          errorMessage={fieldErrors.authType}
        >
          {(controlProps) => (
            <SelectInput
              {...controlProps}
              options={descriptor.authTypes.map((option) => ({
                value: option.type,
                label: option.label,
              }))}
              value={values.authType}
              onValueChange={(chosen) => updateField("authType", chosen)}
            />
          )}
        </FormField>
        {values.authType === MICROSOFT_SIGN_IN && (
          <FormField
            label="Microsoft scopes"
            isRequired
            helperText="What each person's sign-in asks for, separated by spaces. Azure DevOps: https://mcp.dev.azure.com/.default. Changing them asks everyone to sign in again."
            errorMessage={fieldErrors.oauthScopes}
          >
            {(controlProps) => (
              <TextInput
                {...controlProps}
                placeholder="https://mcp.dev.azure.com/.default"
                spellCheck={false}
                value={values.oauthScopes}
                onChange={(event) => updateField("oauthScopes", event.target.value)}
              />
            )}
          </FormField>
        )}
        {!existing && (
          <FormField
            label="Tool name prefix"
            helperText="Optional. Part of every tool's name and can't be changed later."
            errorMessage={fieldErrors.alias}
          >
            {(controlProps) => (
              <TextInput
                {...controlProps}
                maxLength={descriptor.maxAliasLength}
                value={values.alias}
                onChange={(event) => updateField("alias", event.target.value)}
              />
            )}
          </FormField>
        )}
        <FormField
          label="Request timeout in seconds"
          helperText={`Optional, up to ${descriptor.maxTimeoutSeconds}.`}
          errorMessage={fieldErrors.timeoutSeconds}
        >
          {(controlProps) => (
            <TextInput
              {...controlProps}
              inputMode="numeric"
              value={values.timeoutSeconds}
              onChange={(event) => updateField("timeoutSeconds", event.target.value)}
            />
          )}
        </FormField>
        <Checkbox
          label="Enabled"
          description="Turned off, none of its tools can run."
          checked={values.enabled}
          onCheckedChange={(isChecked) => updateField("enabled", isChecked)}
        />
      </form>
    </Modal>
  );
}
