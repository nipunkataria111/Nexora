import { useState } from "react";
import type { SerializedAppError } from "../../../errors";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { hasRoleChange } from "../api/workflowsApi";
import {
  changeWorkflowStatus,
  saveDetails,
  selectWorkflowSummaries,
} from "../store/workflowsSlice";
import type { WorkflowDetail, WorkflowDetailsFormValues, WorkflowStatus } from "../types";
import {
  validateWorkflowDetailsForm,
  type WorkflowDetailsFieldErrors,
} from "./workflowFormValidation";

function pickFieldErrors(fieldErrors: Record<string, string> | undefined) {
  const { name, description, maxTokens, assignedRoleIds } = fieldErrors ?? {};
  return { name, description, maxTokens, assignedRoleIds };
}

function toFormValues(workflow: WorkflowDetail): WorkflowDetailsFormValues {
  return {
    name: workflow.name,
    description: workflow.description,
    maxTokens: workflow.maxTokens?.toString() ?? "",
    assignedRoleIds: workflow.assignedRoles.map((role) => role.id),
  };
}

/** Details tab: edits the workflow's name, description, status and token limit. */
export function useWorkflowDetailsForm(workflow: WorkflowDetail) {
  const dispatch = useAppDispatch();
  const summaries = useAppSelector(selectWorkflowSummaries);
  const [isEditing, setIsEditing] = useState(false);
  const [formValues, setFormValues] = useState<WorkflowDetailsFormValues>(() =>
    toFormValues(workflow),
  );
  const [status, setStatus] = useState<WorkflowStatus>(workflow.status);
  const [fieldErrors, setFieldErrors] = useState<WorkflowDetailsFieldErrors>({});
  const [isSaving, setIsSaving] = useState(false);

  function startEditing() {
    setFormValues(toFormValues(workflow));
    setStatus(workflow.status);
    setFieldErrors({});
    setIsEditing(true);
  }

  function updateField(fieldName: "name" | "description" | "maxTokens", fieldValue: string) {
    setFormValues((previousValues) => ({ ...previousValues, [fieldName]: fieldValue }));
    setFieldErrors((previousErrors) => ({ ...previousErrors, [fieldName]: undefined }));
  }

  function changeAssignedRoles(assignedRoleIds: string[]) {
    setFormValues((previousValues) => ({ ...previousValues, assignedRoleIds }));
    setFieldErrors((previousErrors) => ({ ...previousErrors, assignedRoleIds: undefined }));
  }

  async function submit() {
    // Other workflows' names; the list may not be loaded when the page was opened directly.
    const otherNames = summaries
      .filter((summary) => summary.id !== workflow.id)
      .map((summary) => summary.name);
    const storedValues = toFormValues(workflow);
    const validationErrors = validateWorkflowDetailsForm(
      formValues,
      otherNames,
      storedValues.maxTokens,
    );
    setFieldErrors(validationErrors);
    if (Object.keys(validationErrors).length > 0) return;

    // Only what changed is sent: the details with the workflow, the status on its own endpoint.
    const haveDetailsChanged =
      formValues.name.trim() !== storedValues.name ||
      formValues.description.trim() !== storedValues.description ||
      formValues.maxTokens.trim() !== storedValues.maxTokens ||
      hasRoleChange(workflow, formValues.assignedRoleIds);
    const hasStatusChanged = status !== workflow.status;
    if (!haveDetailsChanged && !hasStatusChanged) {
      setIsEditing(false);
      return;
    }

    setIsSaving(true);
    try {
      let savedWorkflow = workflow;
      if (haveDetailsChanged) {
        savedWorkflow = await dispatch(
          saveDetails({ workflowId: workflow.id, details: formValues }),
        ).unwrap();
      }
      if (hasStatusChanged) {
        savedWorkflow = await dispatch(
          changeWorkflowStatus({ workflowId: workflow.id, status }),
        ).unwrap();
      }
      setIsEditing(false);
      dispatch(toastShown(`${savedWorkflow.name} saved.`, "success"));
    } catch (rejection) {
      const saveError = rejection as SerializedAppError;
      if (saveError.code === "VALIDATION_ERROR") {
        setFieldErrors(pickFieldErrors(saveError.fieldErrors));
      }
      if (saveError.code !== "UNAUTHORIZED") dispatch(toastShown(saveError.message, "error"));
    } finally {
      setIsSaving(false);
    }
  }

  return {
    isEditing,
    startEditing,
    cancelEditing: () => setIsEditing(false),
    formValues,
    fieldErrors,
    updateField,
    changeAssignedRoles,
    status,
    setStatus,
    isSaving,
    submit: () => void submit(),
  };
}
