import { requireAction, useActionAccess } from "../../../authorization";
import type { FormEvent } from "react";
import { Badge } from "../../../components/Badge";
import { Button } from "../../../components/Button";
import { DefinitionList } from "../../../components/DefinitionList";
import { FormField } from "../../../components/FormField";
import { Panel } from "../../../components/Panel";
import { SelectInput } from "../../../components/SelectInput";
import { TextArea } from "../../../components/TextArea";
import { TextInput } from "../../../components/TextInput";
import { formatInteger } from "../../../utils/formatters";
import { useWorkflowDetailsForm } from "../hooks/useWorkflowDetailsForm";
import { RoleAssignmentField } from "./RoleAssignmentField";
import {
  WORKFLOW_DESCRIPTION_MAX_LENGTH,
  WORKFLOW_NAME_MAX_LENGTH,
} from "../hooks/workflowFormValidation";
import type { WorkflowDetail } from "../types";
import {
  WORKFLOW_STATUS_DISPLAY,
  WORKFLOW_STATUS_OPTIONS,
  WORKFLOW_TOKENS_LABELS,
} from "../workflowLabels";
import styles from "./WorkflowDetailsTab.module.scss";

const FORM_ID = "workflow-details-form";

interface WorkflowDetailsTabProps {
  workflow: WorkflowDetail;
}

/** Name, description, status and token limit can be edited; nodes and version are read-only. */
export function WorkflowDetailsTab({ workflow }: WorkflowDetailsTabProps) {
  const statusDisplay = WORKFLOW_STATUS_DISPLAY[workflow.status];
  const detailsForm = useWorkflowDetailsForm(workflow);
  const { formValues, fieldErrors } = detailsForm;
  // Editing needs the update action; changing the status (or saving an active workflow, which publishes it) needs the publish action.
  const updateAccess = useActionAccess(requireAction("workflow.update"));
  const publishAccess = useActionAccess(requireAction("workflow.publish"));
  // Only someone who sees every workflow may leave one open to everyone again.
  const viewAllAccess = useActionAccess(requireAction("workflow.view_all"));
  const savePublishes = workflow.status === "active" || detailsForm.status === "active";
  const saveBlocked = savePublishes && !publishAccess.isAllowed;

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    detailsForm.submit();
  }

  // Who sees it: the roles of its phase; only an older workflow, in no phase, has roles of its own.
  const accessItems = workflow.phase
    ? [
        { term: "Phase", description: workflow.phase.name },
        {
          term: "Seen by",
          description: workflow.phase.roleRestricted
            ? workflow.phase.roles.map((role) => role.name).join(", ")
            : "Everyone who may read workflows (its phase has no roles yet)",
        },
      ]
    : [
        {
          term: "Assigned roles",
          description: workflow.assignedRoles.map((role) => role.name).join(", ") || "Everyone",
        },
      ];

  const readOnlyItems = [
    { term: "Nodes", description: formatInteger(workflow.steps.length) },
    { term: "Version", description: workflow.version || "—" },
  ];

  return (
    <Panel
      title="Workflow details"
      headerActions={
        detailsForm.isEditing ? (
          <>
            <Button size="sm" onClick={detailsForm.cancelEditing} disabled={detailsForm.isSaving}>
              Cancel
            </Button>
            <Button
              size="sm"
              variant="primary"
              type="submit"
              form={FORM_ID}
              isLoading={detailsForm.isSaving}
              disabled={saveBlocked}
              title={
                saveBlocked
                  ? "Saving an active workflow publishes it, which you don't have permission to do."
                  : undefined
              }
            >
              Save
            </Button>
          </>
        ) : (
          <Button
            size="sm"
            leadingIcon="pencil"
            onClick={detailsForm.startEditing}
            {...updateAccess.buttonProps}
          >
            Edit
          </Button>
        )
      }
    >
      {detailsForm.isEditing ? (
        <form id={FORM_ID} className={styles.form} onSubmit={handleSubmit} noValidate>
          <FormField label="Name" isRequired errorMessage={fieldErrors.name}>
            {(controlProps) => (
              <TextInput
                {...controlProps}
                maxLength={WORKFLOW_NAME_MAX_LENGTH}
                value={formValues.name}
                onChange={(event) => detailsForm.updateField("name", event.target.value)}
              />
            )}
          </FormField>
          <FormField
            label="Description"
            isRequired
            errorMessage={fieldErrors.description}
            helperText={`${formValues.description.length}/${WORKFLOW_DESCRIPTION_MAX_LENGTH} characters`}
          >
            {(controlProps) => (
              <TextArea
                {...controlProps}
                rows={4}
                maxLength={WORKFLOW_DESCRIPTION_MAX_LENGTH}
                value={formValues.description}
                onChange={(event) => detailsForm.updateField("description", event.target.value)}
              />
            )}
          </FormField>
          <FormField label="Status" helperText="Only active workflows can run.">
            {(controlProps) => (
              <SelectInput
                {...controlProps}
                options={WORKFLOW_STATUS_OPTIONS}
                value={detailsForm.status}
                onValueChange={detailsForm.setStatus}
                disabled={!publishAccess.isAllowed}
              />
            )}
          </FormField>
          <FormField
            label={WORKFLOW_TOKENS_LABELS.label}
            isRequired={workflow.maxTokens !== null}
            helperText={WORKFLOW_TOKENS_LABELS.helperText}
            errorMessage={fieldErrors.maxTokens}
          >
            {(controlProps) => (
              // A text input: a number input reports mistyped text as blank.
              <TextInput
                {...controlProps}
                inputMode="numeric"
                value={formValues.maxTokens}
                onChange={(event) => detailsForm.updateField("maxTokens", event.target.value)}
              />
            )}
          </FormField>
          {workflow.phase === null && (
            // Only an older workflow, in no phase, has roles of its own: the others take their phase's roles.
            <RoleAssignmentField
              selectedIds={formValues.assignedRoleIds}
              onChange={detailsForm.changeAssignedRoles}
              errorMessage={fieldErrors.assignedRoleIds}
              helperText={
                viewAllAccess.isAllowed
                  ? "Only these roles, the creator and project administrators see it. With none selected, everyone who may read workflows does."
                  : "Only these roles, the creator and project administrators see it. Keep one of your own roles selected."
              }
            />
          )}
          <DefinitionList columns={2} items={[...accessItems, ...readOnlyItems]} />
        </form>
      ) : (
        <DefinitionList
          columns={2}
          items={[
            { term: "Name", description: workflow.name },
            { term: "Description", description: workflow.description || "—" },
            {
              term: "Status",
              description: <Badge tone={statusDisplay.tone}>{statusDisplay.label}</Badge>,
            },
            {
              term: WORKFLOW_TOKENS_LABELS.label,
              description: workflow.maxTokens === null ? "—" : formatInteger(workflow.maxTokens),
            },
            ...accessItems,
            ...readOnlyItems,
          ]}
        />
      )}
    </Panel>
  );
}
