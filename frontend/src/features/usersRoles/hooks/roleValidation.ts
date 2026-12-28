import type { Role, RoleFieldErrors, RoleFormField, RoleFormValues } from "../types";

/** Backend field name → form field (`CreateApplicationRoleRequest.permissions` is `permissionIds` here). */
export const ROLE_FORM_FIELD_NAMES = { permissions: "permissionIds" } as const;

const FORM_FIELDS: readonly RoleFormField[] = ["name", "description", "permissionIds"];

export function pickRoleFieldErrors(fieldErrors: Record<string, string> | undefined) {
  const roleFieldErrors: RoleFieldErrors = {};
  Object.entries(fieldErrors ?? {}).forEach(([backendFieldName, message]) => {
    const fieldName =
      ROLE_FORM_FIELD_NAMES[backendFieldName as keyof typeof ROLE_FORM_FIELD_NAMES] ??
      backendFieldName;
    const formField = FORM_FIELDS.find((candidate) => candidate === fieldName);
    if (formField) roleFieldErrors[formField] = message;
  });
  return roleFieldErrors;
}

/**
 * Client-side validation is for UX only: the backend validates independently. The spec marks no
 * field as required, so only a blank name is rejected (a nameless role can't be told apart).
 */
export function validateRoleForm(
  formValues: RoleFormValues,
  otherRoles: readonly Pick<Role, "name">[],
): RoleFieldErrors {
  const fieldErrors: RoleFieldErrors = {};
  const trimmedName = formValues.name.trim();
  if (!trimmedName) {
    fieldErrors.name = "Enter a name for this role.";
  } else if (
    otherRoles.some((role) => role.name.trim().toLowerCase() === trimmedName.toLowerCase())
  ) {
    fieldErrors.name = "A role with this name already exists.";
  }
  return fieldErrors;
}
