import { useEffect, useState } from "react";
import type { SerializedAppError } from "../../../errors";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import {
  addWorkflow,
  loadWorkflowTypes,
  selectWorkflowTypes,
  selectWorkflowTypesStatus,
} from "../store/workflowsSlice";
import type { CreateWorkflowFormField, CreateWorkflowFormValues, WorkflowDetail } from "../types";
import {
  validateCreateWorkflowForm,
  type CreateWorkflowFieldErrors,
} from "./workflowFormValidation";

const INITIAL_VALUES: CreateWorkflowFormValues = {
  name: "",
  description: "",
  workflowTypeId: "",
  phaseId: "",
};
const FORM_FIELDS: readonly CreateWorkflowFormField[] = [
  "name",
  "description",
  "workflowTypeId",
  "phaseId",
];

function pickFieldErrors(fieldErrors: Record<string, string> | undefined) {
  const formFieldErrors: CreateWorkflowFieldErrors = {};
  Object.entries(fieldErrors ?? {}).forEach(([fieldName, fieldMessage]) => {
    const matchingField = FORM_FIELDS.find((formField) => formField === fieldName);
    if (matchingField) formFieldErrors[matchingField] = fieldMessage;
  });
  return formFieldErrors;
}

interface UseCreateWorkflowFormOptions {
  existingNames: readonly string[];
  onCreated: (createdWorkflow: WorkflowDetail, workflowTypeId: string) => void;
}

export function useCreateWorkflowForm({ existingNames, onCreated }: UseCreateWorkflowFormOptions) {
  const dispatch = useAppDispatch();
  const [formValues, setFormValues] = useState(INITIAL_VALUES);
  const [fieldErrors, setFieldErrors] = useState<CreateWorkflowFieldErrors>({});
  const [isSaving, setIsSaving] = useState(false);
  const workflowTypes = useAppSelector(selectWorkflowTypes);
  const workflowTypesStatus = useAppSelector(selectWorkflowTypesStatus);

  useEffect(() => {
    if (workflowTypesStatus === "idle") void dispatch(loadWorkflowTypes());
  }, [dispatch, workflowTypesStatus]);

  // Default to the first type the backend lists that can run here, once types arrive.
  const defaultTypeId =
    workflowTypes.find((workflowType) => workflowType.available)?.id ?? workflowTypes[0]?.id ?? "";
  const effectiveValues = formValues.workflowTypeId
    ? formValues
    : { ...formValues, workflowTypeId: defaultTypeId };

  function updateField(fieldName: "name" | "description", fieldValue: string) {
    setFormValues((previousValues) => ({ ...previousValues, [fieldName]: fieldValue }));
    setFieldErrors((previousErrors) => ({ ...previousErrors, [fieldName]: undefined }));
  }

  function changeWorkflowType(workflowTypeId: string) {
    setFormValues((previousValues) => ({ ...previousValues, workflowTypeId }));
    setFieldErrors((previousErrors) => ({ ...previousErrors, workflowTypeId: undefined }));
  }

  function changePhase(phaseId: string) {
    setFormValues((previousValues) => ({ ...previousValues, phaseId }));
    setFieldErrors((previousErrors) => ({ ...previousErrors, phaseId: undefined }));
  }

  async function submit() {
    const validationErrors = validateCreateWorkflowForm(effectiveValues, existingNames);
    setFieldErrors(validationErrors);
    if (Object.keys(validationErrors).length > 0) return;

    setIsSaving(true);
    try {
      const createdWorkflow = await dispatch(addWorkflow(effectiveValues)).unwrap();
      dispatch(
        toastShown(`${createdWorkflow.name} created (inactive until you activate it).`, "success"),
      );
      onCreated(createdWorkflow, effectiveValues.workflowTypeId);
    } catch (rejection) {
      const createError = rejection as SerializedAppError;
      if (createError.code === "VALIDATION_ERROR") {
        setFieldErrors(pickFieldErrors(createError.fieldErrors));
      }
      if (createError.code !== "UNAUTHORIZED") dispatch(toastShown(createError.message, "error"));
      setIsSaving(false);
    }
  }

  return {
    formValues: effectiveValues,
    fieldErrors,
    isSaving,
    workflowTypes,
    isLoadingWorkflowTypes: workflowTypesStatus === "idle" || workflowTypesStatus === "loading",
    hasWorkflowTypesFailed: workflowTypesStatus === "failed",
    updateField,
    changeWorkflowType,
    changePhase,
    submit: () => void submit(),
  };
}
