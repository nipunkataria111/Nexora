import type { CreateSkillFormValues, SkillSettingsValues } from "../types";

export const SKILL_NAME_MAX_LENGTH = 80;
export const SKILL_DESCRIPTION_MAX_LENGTH = 1024;

export type CreateSkillFieldErrors = Partial<Record<"name" | "description" | "file", string>>;

/** Add Skill: name and description are required; uploading also needs a file. */
export function validateCreateSkillForm(
  formValues: CreateSkillFormValues,
  hasUploadedFile: boolean,
  existingNames: readonly string[],
): CreateSkillFieldErrors {
  const fieldErrors: CreateSkillFieldErrors = {};
  const trimmedName = formValues.name.trim();
  if (!trimmedName) {
    fieldErrors.name = "Enter a skill name.";
  } else if (
    existingNames.some((existingName) => existingName.toLowerCase() === trimmedName.toLowerCase())
  ) {
    fieldErrors.name = "A skill with this name already exists.";
  }
  if (!formValues.description.trim()) fieldErrors.description = "Describe what this skill does.";
  if (formValues.creationMethod === "upload" && !hasUploadedFile) {
    fieldErrors.file = "Choose a file to upload, or create the skill manually.";
  }
  return fieldErrors;
}

export type SkillSettingsErrors = Partial<Record<"name" | "description", string>>;

/** Skill Editor rules checked by Validate and required before Activate. UX only. */
export function validateSkillSettings(settings: SkillSettingsValues): SkillSettingsErrors {
  const settingsErrors: SkillSettingsErrors = {};
  if (!settings.name.trim()) settingsErrors.name = "Enter a skill name.";
  if (!settings.description.trim()) settingsErrors.description = "Describe what this skill does.";
  return settingsErrors;
}

export function countSettingsErrors(settingsErrors: SkillSettingsErrors): number {
  return Object.values(settingsErrors).filter(Boolean).length;
}
