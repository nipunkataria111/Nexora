import { useState } from "react";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { resolvePermissionRefs } from "../permissionModel";
import { saveRole, selectRoles } from "../store/usersRolesSlice";
import type { Permission, Role, RoleFieldErrors, RoleFormField, RoleFormValues } from "../types";
import { notifyFailure } from "./notifyFailure";
import { pickRoleFieldErrors, validateRoleForm } from "./roleValidation";

function buildInitialValues(
  existingRole: Role | null,
  catalogue: readonly Permission[],
): { formValues: RoleFormValues; unresolvedRefs: string[] } {
  if (!existingRole) {
    return { formValues: { name: "", description: "", permissionIds: [] }, unresolvedRefs: [] };
  }
  const { resolved, unresolved } = resolvePermissionRefs(existingRole.permissionRefs, catalogue);
  return {
    formValues: {
      name: existingRole.name,
      description: existingRole.description,
      permissionIds: resolved.map((permission) => permission.id),
    },
    unresolvedRefs: unresolved,
  };
}

interface UseRoleEditorOptions {
  existingRole: Role | null;
  catalogue: readonly Permission[];
  onSaved: () => void;
}

/**
 * Form state for creating or editing a role. A failed save keeps everything the user entered and
 * puts the backend's field errors next to the right inputs.
 */
export function useRoleEditor({ existingRole, catalogue, onSaved }: UseRoleEditorOptions) {
  const dispatch = useAppDispatch();
  const { items: allRoles } = useAppSelector(selectRoles);
  const [initial] = useState(() => buildInitialValues(existingRole, catalogue));
  const [formValues, setFormValues] = useState(initial.formValues);
  const [fieldErrors, setFieldErrors] = useState<RoleFieldErrors>({});
  const [isSaving, setIsSaving] = useState(false);

  function updateField<TField extends RoleFormField>(
    fieldName: TField,
    fieldValue: RoleFormValues[TField],
  ) {
    setFormValues((previous) => ({ ...previous, [fieldName]: fieldValue }));
    setFieldErrors((previous) => ({ ...previous, [fieldName]: undefined }));
  }

  async function submit() {
    const otherRoles = allRoles.filter((role) => role.id !== existingRole?.id);
    const validationErrors = validateRoleForm(formValues, otherRoles);
    setFieldErrors(validationErrors);
    if (Object.keys(validationErrors).length > 0) return;

    setIsSaving(true);
    try {
      await dispatch(saveRole({ roleId: existingRole?.id ?? null, formValues })).unwrap();
      dispatch(toastShown(existingRole ? "Role updated." : "Role created.", "success"));
      onSaved();
    } catch (rejection) {
      const failure = notifyFailure(dispatch, rejection);
      if (failure.code === "VALIDATION_ERROR") {
        setFieldErrors(pickRoleFieldErrors(failure.fieldErrors));
      }
    } finally {
      setIsSaving(false);
    }
  }

  return {
    formValues,
    fieldErrors,
    isEditing: existingRole !== null,
    isSaving,
    /** Permissions on the role that the catalogue doesn't contain: they are dropped on save. */
    unresolvedRefs: initial.unresolvedRefs,
    updateField,
    submit,
  };
}
