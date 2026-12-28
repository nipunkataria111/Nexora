import { useId, type FormEvent } from "react";
import { Button } from "../../../components/Button";
import { Checkbox } from "../../../components/Checkbox";
import { FormField } from "../../../components/FormField";
import { Modal } from "../../../components/Modal";
import { SelectInput } from "../../../components/SelectInput";
import { TextInput } from "../../../components/TextInput";
import { useToolReview } from "../hooks/useToolReview";
import { describeChangedFields, describeEffect } from "../integrationLabels";
import type { CatalogTool, IntegrationDescriptor } from "../types";
import { ToolDefinitionPreview } from "./ToolDefinitionPreview";
import styles from "./ToolReviewModal.module.scss";

interface ToolReviewModalProps {
  integrationId: string;
  tool: CatalogTool;
  descriptor: IntegrationDescriptor;
  onClose: () => void;
}

export function ToolReviewModal({
  integrationId,
  tool,
  descriptor,
  onClose,
}: ToolReviewModalProps) {
  const formId = useId();
  const {
    values,
    fieldErrors,
    formError,
    pendingDecision,
    effects,
    isApprovalLocked,
    updateField,
    approve,
    reject,
  } = useToolReview(integrationId, tool, descriptor, onClose);
  const current = tool.current;
  if (!current) return null;
  const isBusy = pendingDecision !== "";

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    approve();
  }

  return (
    <Modal
      size="lg"
      title={`Review ${tool.remoteName}`}
      subtitle="The server wrote the description and schema below, and agents' models read them. Approve only what you trust."
      closeLabel="Close"
      onClose={onClose}
      footerStart={
        current.reviewState === "pending" ? (
          <Button
            variant="danger"
            onClick={reject}
            disabled={isBusy}
            isLoading={pendingDecision === "reject"}
          >
            Reject
          </Button>
        ) : undefined
      }
      footerEnd={
        <>
          <Button onClick={onClose} disabled={isBusy}>
            Cancel
          </Button>
          <Button
            type="submit"
            form={formId}
            variant="primary"
            disabled={isBusy}
            isLoading={pendingDecision === "approve"}
          >
            {current.reviewState === "approved" ? "Save policy" : "Approve"}
          </Button>
        </>
      }
    >
      <div className={styles.review}>
        {tool.status === "changed" && (
          <p className={styles.notice}>
            The server changed this tool since it was approved:{" "}
            {describeChangedFields(tool.changedFields)}. It stays suspended until you approve the
            new definition.
          </p>
        )}
        <div className={tool.status === "changed" && tool.approved ? styles.comparison : undefined}>
          <ToolDefinitionPreview title="Listed definition" definition={current} />
          {tool.status === "changed" && tool.approved && (
            <ToolDefinitionPreview title="Approved definition" definition={tool.approved} />
          )}
        </div>
        <form id={formId} className={styles.form} onSubmit={handleSubmit} noValidate>
          {formError && (
            <p className={styles.formError} role="alert">
              {formError}
            </p>
          )}
          <FormField label="Effect of a call" isRequired errorMessage={fieldErrors.effect}>
            {(controlProps) => (
              <SelectInput
                {...controlProps}
                placeholder="Choose an effect"
                options={effects.map((effect) => ({
                  value: effect,
                  label: describeEffect(effect),
                }))}
                value={values.effect}
                onValueChange={(effect) => updateField("effect", effect)}
              />
            )}
          </FormField>
          <Checkbox
            label="Requires approval"
            description={
              isApprovalLocked
                ? "Required for this effect or for what the server claims."
                : "A run pauses before each call until someone approves it."
            }
            checked={values.requiresApproval || isApprovalLocked}
            disabled={isApprovalLocked}
            onCheckedChange={(isChecked) => updateField("requiresApproval", isChecked)}
          />
          <Checkbox
            label="Safe to repeat (idempotent)"
            description="Only if calling it twice with the same input can't do anything twice. Otherwise a call without a clear answer stops the run."
            checked={values.isIdempotent}
            onCheckedChange={(isChecked) => updateField("isIdempotent", isChecked)}
          />
          {values.isIdempotent && (
            <div className={styles.columns}>
              <FormField label="Retries" errorMessage={fieldErrors.maxRetries}>
                {(controlProps) => (
                  <TextInput
                    {...controlProps}
                    inputMode="numeric"
                    value={values.maxRetries}
                    onChange={(event) => updateField("maxRetries", event.target.value)}
                  />
                )}
              </FormField>
              <FormField
                label="Seconds before the first retry"
                errorMessage={fieldErrors.retryBaseDelaySeconds}
              >
                {(controlProps) => (
                  <TextInput
                    {...controlProps}
                    inputMode="decimal"
                    value={values.retryBaseDelaySeconds}
                    onChange={(event) => updateField("retryBaseDelaySeconds", event.target.value)}
                  />
                )}
              </FormField>
            </div>
          )}
          <FormField
            label="Timeout in seconds"
            helperText="Optional. Empty uses the integration's timeout."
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
          {tool.status !== "active" && (
            <Checkbox
              label="Activate after approving"
              checked={values.activate}
              onCheckedChange={(isChecked) => updateField("activate", isChecked)}
            />
          )}
        </form>
      </div>
    </Modal>
  );
}
