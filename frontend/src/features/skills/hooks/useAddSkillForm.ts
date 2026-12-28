import { useState } from "react";
import { useNavigate } from "react-router";
import type { SerializedAppError } from "../../../errors";
import { useAppDispatch } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { UPLOADABLE_SKILL_EXTENSIONS } from "../skillLabels";
import { buildSkillEditorPath } from "../skillRoutes";
import { addSkill } from "../store/skillsSlice";
import type { CreateSkillFormValues, SkillCreationMethod } from "../types";
import { validateCreateSkillForm, type CreateSkillFieldErrors } from "./skillValidation";

const MAX_UPLOAD_BYTES = 5 * 1024 * 1024;

export interface SelectedUpload {
  file: File;
  isSupported: boolean;
}

function isSupportedUpload(file: File): boolean {
  const lowerCaseName = file.name.toLowerCase();
  return (
    file.size <= MAX_UPLOAD_BYTES &&
    UPLOADABLE_SKILL_EXTENSIONS.some((extension) => lowerCaseName.endsWith(extension))
  );
}

/** Add Skill dialog: name, description and how to start (upload a file or a blank SKILL.md). */
export function useAddSkillForm(existingNames: readonly string[]) {
  const dispatch = useAppDispatch();
  const navigate = useNavigate();
  const [formValues, setFormValues] = useState<CreateSkillFormValues>({
    name: "",
    description: "",
    creationMethod: "upload",
  });
  const [selectedUpload, setSelectedUpload] = useState<SelectedUpload | null>(null);
  const [fieldErrors, setFieldErrors] = useState<CreateSkillFieldErrors>({});
  const [isSaving, setIsSaving] = useState(false);

  const canContinue =
    Boolean(formValues.name.trim() && formValues.description.trim()) &&
    (formValues.creationMethod === "manual" || Boolean(selectedUpload?.isSupported));

  function updateText(fieldName: "name" | "description", fieldValue: string) {
    setFormValues((currentValues) => ({ ...currentValues, [fieldName]: fieldValue }));
    setFieldErrors((currentErrors) => ({ ...currentErrors, [fieldName]: undefined }));
  }

  function chooseMethod(creationMethod: SkillCreationMethod) {
    setFormValues((currentValues) => ({ ...currentValues, creationMethod }));
    setFieldErrors((currentErrors) => ({ ...currentErrors, file: undefined }));
  }

  function selectFile(file: File) {
    const upload = { file, isSupported: isSupportedUpload(file) };
    setSelectedUpload(upload);
    setFieldErrors((currentErrors) => ({
      ...currentErrors,
      file: upload.isSupported
        ? undefined
        : `Use ${UPLOADABLE_SKILL_EXTENSIONS.join(", ")} up to 5 MB.`,
    }));
  }

  async function submit() {
    const validationErrors = validateCreateSkillForm(
      formValues,
      Boolean(selectedUpload?.isSupported),
      existingNames,
    );
    setFieldErrors(validationErrors);
    if (Object.keys(validationErrors).length > 0) return;

    setIsSaving(true);
    try {
      const upload = formValues.creationMethod === "upload" ? selectedUpload?.file : null;
      // Text files are sent as-is; a .zip package is sent by name for the backend to unpack.
      const uploadedFiles = upload
        ? [
            {
              name: upload.name,
              content: upload.name.toLowerCase().endsWith(".zip") ? "" : await upload.text(),
            },
          ]
        : [];
      const createdSkill = await dispatch(addSkill({ formValues, uploadedFiles })).unwrap();
      dispatch(toastShown(`${createdSkill.name} created as a draft.`, "success"));
      navigate(buildSkillEditorPath(createdSkill.id));
    } catch (rejection) {
      const createError = rejection as SerializedAppError;
      if (createError.code === "VALIDATION_ERROR") {
        setFieldErrors({
          name: createError.fieldErrors?.name,
          description: createError.fieldErrors?.description,
        });
      }
      if (createError.code !== "UNAUTHORIZED") dispatch(toastShown(createError.message, "error"));
      setIsSaving(false);
    }
  }

  return {
    formValues,
    fieldErrors,
    selectedUpload,
    canContinue,
    isSaving,
    updateText,
    chooseMethod,
    selectFile,
    clearFile: () => setSelectedUpload(null),
    submit: () => void submit(),
  };
}
