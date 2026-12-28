import { type FormEvent } from "react";
import { Button } from "../../../components/Button";
import { FormField } from "../../../components/FormField";
import { Modal } from "../../../components/Modal";
import { SelectInput } from "../../../components/SelectInput";
import { TextArea } from "../../../components/TextArea";
import { TextInput } from "../../../components/TextInput";
import { useProjectPhases } from "../../projectConfiguration";
import { useProjectScope } from "../../projects";
import {
  WORKFLOW_DESCRIPTION_MAX_LENGTH,
  WORKFLOW_NAME_MAX_LENGTH,
} from "../hooks/workflowFormValidation";
import { useCreateWorkflowForm } from "../hooks/useCreateWorkflowForm";
import type { WorkflowDetail } from "../types";
import styles from "./CreateWorkflowModal.module.scss";

const FORM_ID = "create-workflow-form";

interface CreateWorkflowModalProps {
  existingNames: readonly string[];
  onClose: () => void;
  /** `workflowTypeId`: the type picked here (a new workflow has no steps yet to say it). */
  onCreated: (createdWorkflow: WorkflowDetail, workflowTypeId: string) => void;
}

export function CreateWorkflowModal({
  existingNames,
  onClose,
  onCreated,
}: CreateWorkflowModalProps) {
  const { projectId } = useProjectScope();
  const phases = useProjectPhases(projectId);
  // A workflow is created inside a phase: the roles of that phase decide who sees it.
  const phaseChoices = phases.plan?.phases ?? [];

  const createForm = useCreateWorkflowForm({ existingNames, onCreated });
  const { formValues, fieldErrors, isSaving, updateField, submit } = createForm;
  const chosenPhase = phaseChoices.find((phase) => phase.id === formValues.phaseId);
  const selectedType = createForm.workflowTypes.find(
    (workflowType) => workflowType.id === formValues.workflowTypeId,
  );
  // The backend's registry: only the types the installed agent framework can run are offered.
  const typeOptions = createForm.workflowTypes
    .filter((workflowType) => workflowType.available)
    .map((workflowType) => ({ value: workflowType.id, label: workflowType.name }));

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    submit();
  }

  return (
    <Modal
      size="sm"
      title="Create workflow"
      subtitle="The new workflow starts inactive and opens in the visual builder."
      closeLabel="Close"
      onClose={onClose}
      footerEnd={
        <>
          <Button onClick={onClose} disabled={isSaving}>
            Cancel
          </Button>
          <Button type="submit" form={FORM_ID} variant="primary" isLoading={isSaving}>
            Create and open builder
          </Button>
        </>
      }
    >
      <form id={FORM_ID} className={styles.form} onSubmit={handleSubmit} noValidate>
        <FormField label="Name" isRequired errorMessage={fieldErrors.name}>
          {(controlProps) => (
            <TextInput
              {...controlProps}
              placeholder="e.g. Release Notes Pipeline"
              maxLength={WORKFLOW_NAME_MAX_LENGTH}
              autoComplete="off"
              value={formValues.name}
              onChange={(event) => updateField("name", event.target.value)}
            />
          )}
        </FormField>

        <FormField label="Description" isRequired errorMessage={fieldErrors.description}>
          {(controlProps) => (
            <TextArea
              {...controlProps}
              rows={3}
              placeholder="What does this workflow automate?"
              maxLength={WORKFLOW_DESCRIPTION_MAX_LENGTH}
              value={formValues.description}
              onChange={(event) => updateField("description", event.target.value)}
            />
          )}
        </FormField>

        {/* The design's templates map to the backend's workflow types (how steps are orchestrated). */}
        <FormField
          label="Workflow type"
          isRequired
          helperText={
            createForm.hasWorkflowTypesFailed
              ? "Couldn't load workflow types. Close and try again."
              : createForm.isLoadingWorkflowTypes
                ? "Loading workflow types…"
                : selectedType?.description
          }
          errorMessage={fieldErrors.workflowTypeId}
        >
          {(controlProps) => (
            <SelectInput
              {...controlProps}
              disabled={typeOptions.length === 0}
              options={typeOptions}
              value={formValues.workflowTypeId}
              onValueChange={createForm.changeWorkflowType}
            />
          )}
        </FormField>

        <FormField
          label="Phase"
          isRequired
          helperText={
            phases.isLoading
              ? "Loading phases…"
              : phaseChoices.length === 0
                ? "This project has no phases yet. Add a phase (with its roles) in the project's configuration first."
                : chosenPhase
                  ? chosenPhase.roleRestricted
                    ? `Seen by: ${chosenPhase.roles.map((role) => role.name).join(", ")}. A workflow in a phase runs only while that phase is open.`
                    : "This phase has no roles yet: everyone who may read workflows sees it."
                  : "The roles of the phase decide who sees this workflow."
          }
          errorMessage={fieldErrors.phaseId ?? phases.errorMessage ?? undefined}
        >
          {(controlProps) => (
            <SelectInput
              {...controlProps}
              disabled={phaseChoices.length === 0}
              options={[
                { value: "", label: phaseChoices.length === 0 ? "No phases" : "Choose a phase" },
                ...phaseChoices.map((phase) => ({ value: phase.id, label: phase.name })),
              ]}
              value={formValues.phaseId}
              onValueChange={createForm.changePhase}
            />
          )}
        </FormField>
      </form>
    </Modal>
  );
}
