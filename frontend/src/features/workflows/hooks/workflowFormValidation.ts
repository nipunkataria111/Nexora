import { OUTPUT_VARIABLE_MAX_LENGTH, OUTPUT_VARIABLE_PATTERN } from "../outputVariableRules";
import type {
  CreateWorkflowFormField,
  CreateWorkflowFormValues,
  WorkflowDetailsFormValues,
  WorkflowNameFormValues,
} from "../types";
import { OUTPUT_VARIABLE_LABELS, WORKFLOW_TOKENS_LABELS } from "../workflowLabels";

export type CreateWorkflowFieldErrors = Partial<Record<CreateWorkflowFormField, string>>;
export type WorkflowDetailsFieldErrors = Partial<Record<keyof WorkflowDetailsFormValues, string>>;

export const WORKFLOW_NAME_MAX_LENGTH = 80;
export const WORKFLOW_DESCRIPTION_MAX_LENGTH = 280;
const DIGITS_ONLY_PATTERN = /^\d+$/;

/** UX only — the backend re-validates. Names must be unique (case-insensitive). */
export function validateCreateWorkflowForm(
  formValues: CreateWorkflowFormValues,
  existingNames: readonly string[],
): CreateWorkflowFieldErrors {
  const fieldErrors: CreateWorkflowFieldErrors = validateNameAndDescription(
    formValues,
    existingNames,
  );
  if (!formValues.workflowTypeId) fieldErrors.workflowTypeId = "Choose a workflow type.";
  if (!formValues.phaseId) fieldErrors.phaseId = "Choose the phase this workflow belongs to.";
  return fieldErrors;
}

/** Name and description, as created or edited on the Details tab. */
function validateNameAndDescription(
  formValues: WorkflowNameFormValues,
  existingNames: readonly string[],
): Partial<Record<keyof WorkflowNameFormValues, string>> {
  const fieldErrors: Partial<Record<keyof WorkflowNameFormValues, string>> = {};
  const trimmedName = formValues.name.trim();
  const trimmedDescription = formValues.description.trim();

  if (!trimmedName) {
    fieldErrors.name = "Enter a workflow name.";
  } else if (trimmedName.length > WORKFLOW_NAME_MAX_LENGTH) {
    fieldErrors.name = `Keep the name under ${WORKFLOW_NAME_MAX_LENGTH} characters.`;
  } else if (
    existingNames.some((existingName) => existingName.toLowerCase() === trimmedName.toLowerCase())
  ) {
    fieldErrors.name = "A workflow with this name already exists.";
  }

  if (!trimmedDescription) {
    fieldErrors.description = "Describe what this workflow automates.";
  } else if (trimmedDescription.length > WORKFLOW_DESCRIPTION_MAX_LENGTH) {
    fieldErrors.description = `Keep the description under ${WORKFLOW_DESCRIPTION_MAX_LENGTH} characters.`;
  }
  return fieldErrors;
}

function isPositiveWholeNumber(text: string): boolean {
  return DIGITS_ONLY_PATTERN.test(text) && Number.isSafeInteger(Number(text)) && Number(text) > 0;
}

/**
 * The Details tab's fields. The token limit is checked only once changed, so a stored value never
 * stops the rest of the form from being saved. A changed limit cannot be blank: the API does not
 * say what clearing it would do.
 */
export function validateWorkflowDetailsForm(
  formValues: WorkflowDetailsFormValues,
  existingNames: readonly string[],
  storedMaxTokens: string,
): WorkflowDetailsFieldErrors {
  const fieldErrors: WorkflowDetailsFieldErrors = validateNameAndDescription(
    formValues,
    existingNames,
  );
  const maxTokens = formValues.maxTokens.trim();
  if (maxTokens !== storedMaxTokens && !isPositiveWholeNumber(maxTokens)) {
    fieldErrors.maxTokens = WORKFLOW_TOKENS_LABELS.invalidError;
  }
  return fieldErrors;
}

/** Optional: a blank output variable lets the backend use its default. */
export function validateOutputVariable(outputVariable: string): string | undefined {
  const trimmedOutputVariable = outputVariable.trim();
  if (!trimmedOutputVariable) return undefined;
  if (trimmedOutputVariable.length > OUTPUT_VARIABLE_MAX_LENGTH) {
    return OUTPUT_VARIABLE_LABELS.tooLongError;
  }
  if (!OUTPUT_VARIABLE_PATTERN.test(trimmedOutputVariable)) {
    return OUTPUT_VARIABLE_LABELS.invalidCharactersError;
  }
  return undefined;
}
