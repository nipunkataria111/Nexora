import { useEffect, useState } from "react";
import { useNavigate } from "react-router";
import type { SerializedAppError } from "../../../errors";
import { ROUTE_PATHS } from "../../../router/routePaths";
import { useAppDispatch } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { projectSaved } from "../../projects";
import { buildConfigurePath, type ConfigureLocationState } from "../projectRoutes";
import { addProject } from "../store/projectConfigurationSlice";
import type { CreateProjectFormValues, PhaseDraft } from "../types";
import { filledPhaseDrafts } from "./phaseDrafts";
import { validateCreateProjectForm, type ProjectFieldErrors } from "./projectFormValidation";
import { useProjectReferenceData } from "./useProjectReferenceData";

type TextField = "name" | "description";
type SelectField = "domainId" | "tenantId" | "projectManagerId" | "status";

const SERVER_FIELDS = ["name", "description", "domainId", "tenantId"] as const;

function buildInitialValues(): CreateProjectFormValues {
  return {
    name: "",
    description: "",
    domainId: "",
    tenantId: "",
    projectManagerId: "",
    status: "active",
    phases: [],
  };
}

export function useCreateProjectForm() {
  const dispatch = useAppDispatch();
  const navigate = useNavigate();
  const referenceData = useProjectReferenceData();
  const [formValues, setFormValues] = useState(buildInitialValues);
  const [fieldErrors, setFieldErrors] = useState<ProjectFieldErrors>({});
  const [isSaving, setIsSaving] = useState(false);
  const [isDiscardConfirmOpen, setIsDiscardConfirmOpen] = useState(false);

  // The design pre-selects the first tenant once the options arrive.
  const firstTenantId = referenceData.formOptions?.tenants[0]?.id ?? "";
  useEffect(() => {
    if (firstTenantId) {
      setFormValues((currentValues) =>
        currentValues.tenantId ? currentValues : { ...currentValues, tenantId: firstTenantId },
      );
    }
  }, [firstTenantId]);

  const isDirty = Boolean(
    formValues.name.trim() ||
    formValues.description.trim() ||
    formValues.domainId ||
    formValues.projectManagerId ||
    filledPhaseDrafts(formValues.phases).length > 0,
  );

  function updateText(fieldName: TextField, fieldValue: string) {
    setFormValues((currentValues) => ({ ...currentValues, [fieldName]: fieldValue }));
    setFieldErrors((currentErrors) => ({ ...currentErrors, [fieldName]: undefined }));
  }

  function updateSelect(fieldName: SelectField, fieldValue: string) {
    setFormValues((currentValues) => ({ ...currentValues, [fieldName]: fieldValue }));
    setFieldErrors((currentErrors) => ({ ...currentErrors, [fieldName]: undefined }));
  }

  function updatePhases(phases: PhaseDraft[]) {
    setFormValues((currentValues) => ({ ...currentValues, phases }));
    setFieldErrors((currentErrors) => ({ ...currentErrors, phases: undefined }));
  }

  function leave() {
    navigate(ROUTE_PATHS.projectConfiguration);
  }

  async function submit() {
    const validationErrors = validateCreateProjectForm(
      formValues,
      referenceData.projects.map((project) => project.name),
      {
        hasDomains: (referenceData.formOptions?.domains.length ?? 0) > 0,
        hasTenants: (referenceData.formOptions?.tenants.length ?? 0) > 0,
      },
    );
    setFieldErrors(validationErrors);
    if (Object.keys(validationErrors).length > 0) return;

    setIsSaving(true);
    try {
      const createdProject = await dispatch(addProject(formValues)).unwrap();
      dispatch(projectSaved({ id: createdProject.id, name: createdProject.name }));
      const locationState: ConfigureLocationState = { isNewlyCreated: true };
      navigate(buildConfigurePath(createdProject.id), { state: locationState });
    } catch (rejection) {
      const createError = rejection as SerializedAppError;
      if (createError.code === "VALIDATION_ERROR") {
        const serverErrors: ProjectFieldErrors = {};
        SERVER_FIELDS.forEach((fieldName) => {
          const fieldMessage = createError.fieldErrors?.[fieldName];
          if (fieldMessage) serverErrors[fieldName] = fieldMessage;
        });
        setFieldErrors(serverErrors);
      }
      if (createError.code !== "UNAUTHORIZED") dispatch(toastShown(createError.message, "error"));
      setIsSaving(false);
    }
  }

  return {
    ...referenceData,
    formValues,
    fieldErrors,
    isSaving,
    updateText,
    updateSelect,
    updatePhases,
    submit: () => void submit(),
    /** Cancel asks before throwing away entered details. */
    cancel: () => (isDirty ? setIsDiscardConfirmOpen(true) : leave()),
    isDiscardConfirmOpen,
    keepEditing: () => setIsDiscardConfirmOpen(false),
    confirmDiscard: leave,
  };
}
