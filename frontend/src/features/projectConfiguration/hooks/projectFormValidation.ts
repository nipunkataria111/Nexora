import type { CreateProjectFormValues, MemberDraft, PhaseDraft } from "../types";
import { filledPhaseDrafts } from "./phaseDrafts";

export const PROJECT_NAME_MAX_LENGTH = 80;
export const PROJECT_DESCRIPTION_MAX_LENGTH = 280;

// Deliberately simple: the backend owns real address validation and directory lookup.
const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export interface ProjectFieldErrors {
  name?: string;
  description?: string;
  domainId?: string;
  tenantId?: string;
  /** Errors keyed by member draft key. */
  members?: Record<string, string>;
  /** Errors keyed by phase draft key. */
  phases?: Record<string, string>;
}

/** Blank rows are ignored; filled rows need a name no earlier row has. */
export function validatePhaseDrafts(phases: readonly PhaseDraft[]): Record<string, string> {
  const phaseErrors: Record<string, string> = {};
  const seenNames = new Set<string>();
  filledPhaseDrafts(phases).forEach((phase) => {
    const name = phase.name.trim().toLowerCase();
    if (!name) phaseErrors[phase.draftKey] = "Enter a phase name.";
    else if (seenNames.has(name)) phaseErrors[phase.draftKey] = "This phase is already listed.";
    else if (phase.roleIds.length === 0) phaseErrors[phase.draftKey] = "Choose at least one role.";
    seenNames.add(name);
  });
  return phaseErrors;
}

/** Blank rows are ignored; filled rows need a valid, unique email and a role. */
export function validateMemberDrafts(members: readonly MemberDraft[]): Record<string, string> {
  const memberErrors: Record<string, string> = {};
  const seenEmails = new Set<string>();
  members.forEach((member) => {
    const normalizedEmail = member.email.trim().toLowerCase();
    if (!normalizedEmail) return;
    if (!EMAIL_PATTERN.test(normalizedEmail)) {
      memberErrors[member.draftKey] = "Enter a valid email address.";
    } else if (seenEmails.has(normalizedEmail)) {
      memberErrors[member.draftKey] = "This person is already listed.";
    } else if (!member.role) {
      memberErrors[member.draftKey] = "Choose a functional role.";
    }
    seenEmails.add(normalizedEmail);
  });
  return memberErrors;
}

/** UX only — the backend re-validates. */
export function validateCreateProjectForm(
  formValues: CreateProjectFormValues,
  existingNames: readonly string[],
  // Domain and tenant are required once any exist (an empty catalogue mustn't block creation).
  available: { hasDomains: boolean; hasTenants: boolean } = { hasDomains: true, hasTenants: true },
): ProjectFieldErrors {
  const fieldErrors: ProjectFieldErrors = {};
  const trimmedName = formValues.name.trim();

  if (!trimmedName) {
    fieldErrors.name = "Enter a project name.";
  } else if (trimmedName.length > PROJECT_NAME_MAX_LENGTH) {
    fieldErrors.name = `Keep the name under ${PROJECT_NAME_MAX_LENGTH} characters.`;
  } else if (
    existingNames.some((existingName) => existingName.toLowerCase() === trimmedName.toLowerCase())
  ) {
    fieldErrors.name = "A project with this name already exists.";
  }
  if (formValues.description.trim().length > PROJECT_DESCRIPTION_MAX_LENGTH) {
    fieldErrors.description = `Keep the description under ${PROJECT_DESCRIPTION_MAX_LENGTH} characters.`;
  }
  if (available.hasDomains && !formValues.domainId) fieldErrors.domainId = "Choose a domain.";
  if (available.hasTenants && !formValues.tenantId) fieldErrors.tenantId = "Choose a tenant.";
  const phaseErrors = validatePhaseDrafts(formValues.phases);
  if (Object.keys(phaseErrors).length > 0) fieldErrors.phases = phaseErrors;

  return fieldErrors;
}
