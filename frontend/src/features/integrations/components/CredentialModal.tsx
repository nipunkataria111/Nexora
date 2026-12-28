import { useId, useState, type FormEvent } from "react";
import { Button } from "../../../components/Button";
import { FormField } from "../../../components/FormField";
import { IconButton } from "../../../components/IconButton";
import { Modal } from "../../../components/Modal";
import { PasswordInput } from "../../../components/PasswordInput";
import { TextInput } from "../../../components/TextInput";
import type { AppError } from "../../../errors";
import { useProjectScope } from "../../projects";
import { startMicrosoftSignIn } from "../api/integrationsApi";
import { externalNavigation } from "../externalNavigation";
import { useCredentialForm } from "../hooks/useCredentialForm";
import type { AuthTypeDescriptor, Integration, IntegrationDescriptor } from "../types";
import styles from "./CredentialModal.module.scss";

interface CredentialModalProps {
  integration: Integration;
  descriptor: IntegrationDescriptor;
  /** The connection is tested with the new credential. */
  shouldTest: boolean;
  onClose: () => void;
}

const SECURITY_NOTE =
  "Yours alone: stored encrypted, used only for runs you start, and sent only to this server. It is never shown again.";

export function CredentialModal({ descriptor, ...formProps }: CredentialModalProps) {
  const authType = descriptor.authTypes.find(
    (option) => option.type === formProps.integration.authType,
  );
  if (!authType || authType.fields.length === 0) return null;
  if (authType.fields.some((field) => field.input === "oauth")) {
    return (
      <MicrosoftSignIn
        integration={formProps.integration}
        authType={authType}
        onClose={formProps.onClose}
      />
    );
  }
  return <CredentialForm authType={authType} {...formProps} />;
}

/** Nothing is typed: the browser goes to Microsoft and comes back to this page, which then shows the outcome. */
function MicrosoftSignIn({
  integration,
  authType,
  onClose,
}: {
  integration: Integration;
  authType: AuthTypeDescriptor;
  onClose: () => void;
}) {
  const { projectId } = useProjectScope();
  const [isStarting, setIsStarting] = useState(false);
  const [errorMessage, setErrorMessage] = useState("");

  async function signIn() {
    if (!projectId) return;
    setIsStarting(true);
    setErrorMessage("");
    try {
      externalNavigation.goTo(await startMicrosoftSignIn(projectId, integration.id));
    } catch (failure) {
      const error = failure as AppError;
      if (error.code !== "UNAUTHORIZED") setErrorMessage(error.message);
      setIsStarting(false);
    }
  }

  return (
    <Modal
      size="sm"
      title={`Connect your account to ${integration.name}`}
      subtitle={authType.description}
      closeLabel="Close"
      onClose={onClose}
      footerEnd={
        <>
          <Button onClick={onClose} disabled={isStarting}>
            Cancel
          </Button>
          <Button variant="primary" isLoading={isStarting} onClick={() => void signIn()}>
            Sign in with Microsoft
          </Button>
        </>
      }
    >
      {errorMessage && (
        <p className={styles.formError} role="alert">
          {errorMessage}
        </p>
      )}
      <p className={styles.note}>
        You will be sent to Microsoft to sign in with your work account, then brought back here. Use
        the same account you use for NEXORA. Your sign-in is yours alone: stored encrypted, used
        only for runs you start, and renewed automatically until you disconnect it or your account
        is disabled.
      </p>
    </Modal>
  );
}

function CredentialForm({
  integration,
  authType,
  shouldTest,
  onClose,
}: Omit<CredentialModalProps, "descriptor"> & { authType: AuthTypeDescriptor }) {
  const formId = useId();
  const form = useCredentialForm(integration, authType, shouldTest, onClose);

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    form.submit();
  }

  return (
    <Modal
      size="sm"
      title={`Connect your account to ${integration.name}`}
      subtitle={authType.description}
      closeLabel="Close"
      onClose={onClose}
      footerEnd={
        <>
          <Button onClick={onClose} disabled={form.isSaving}>
            Cancel
          </Button>
          <Button type="submit" form={formId} variant="primary" isLoading={form.isSaving}>
            {shouldTest ? "Connect and test" : "Connect"}
          </Button>
        </>
      }
    >
      <form id={formId} className={styles.form} onSubmit={handleSubmit} noValidate>
        {form.formError && (
          <p className={styles.formError} role="alert">
            {form.formError}
          </p>
        )}
        {authType.fields.map((field) =>
          field.input === "headers" ? (
            <fieldset key={field.name} className={styles.headers}>
              <legend className={styles.legend}>{field.label}</legend>
              {form.headerRows.map((row, position) => (
                <div key={row.rowId} className={styles.headerRow}>
                  <TextInput
                    aria-label={`Header ${position + 1} name`}
                    placeholder="Header name"
                    autoComplete="off"
                    value={row.name}
                    onChange={(event) => form.updateHeader(row.rowId, { name: event.target.value })}
                  />
                  <PasswordInput
                    aria-label={`Header ${position + 1} value`}
                    placeholder="Value"
                    revealLabel="Show value"
                    concealLabel="Hide value"
                    maxLength={field.maxLength}
                    value={row.value}
                    onChange={(event) =>
                      form.updateHeader(row.rowId, { value: event.target.value })
                    }
                  />
                  <IconButton
                    icon="trash"
                    label={`Remove header ${position + 1}`}
                    disabled={form.headerRows.length === 1}
                    onClick={() => form.removeHeader(row.rowId)}
                  />
                </div>
              ))}
              <Button
                size="sm"
                leadingIcon="plus"
                disabled={field.maxItems !== null && form.headerRows.length >= field.maxItems}
                onClick={form.addHeader}
              >
                Add header
              </Button>
              <p className={styles.note}>{SECURITY_NOTE}</p>
            </fieldset>
          ) : field.input === "text" ? (
            <FormField key={field.name} label={field.label} isRequired>
              {(controlProps) => (
                <TextInput
                  {...controlProps}
                  autoComplete="username"
                  spellCheck={false}
                  maxLength={field.maxLength}
                  value={form.secrets[field.name] ?? ""}
                  onChange={(event) => form.setSecret(field.name, event.target.value)}
                />
              )}
            </FormField>
          ) : (
            <FormField key={field.name} label={field.label} isRequired securityNote={SECURITY_NOTE}>
              {(controlProps) => (
                <PasswordInput
                  {...controlProps}
                  revealLabel={`Show ${field.label.toLowerCase()}`}
                  concealLabel={`Hide ${field.label.toLowerCase()}`}
                  maxLength={field.maxLength}
                  value={form.secrets[field.name] ?? ""}
                  onChange={(event) => form.setSecret(field.name, event.target.value)}
                />
              )}
            </FormField>
          ),
        )}
      </form>
    </Modal>
  );
}
