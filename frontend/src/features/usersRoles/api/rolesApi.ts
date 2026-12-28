import { apiRequest } from "../../../api/apiClient";
import { notSupported } from "../../../api/backendLimits";
import { fetchAllItems } from "../../../api/pagination";
import { fetchVersioned, updateVersioned } from "../../../api/versioned";
import { AppError } from "../../../errors";
import { asArray, asString, isObject } from "../../../utils/guards";
import type { Role, RoleFormValues } from "../types";

const ROLES_PATH = "/roles";

function rolePath(roleId: string): string {
  return `${ROLES_PATH}/${encodeURIComponent(roleId)}`;
}

/** A role (`{ id, name, scope, description, builtIn, permissions }`) → role. */
export function normalizeRole(payload: unknown): Role {
  if (!isObject(payload) || !asString(payload.id)) {
    throw new AppError("UNKNOWN_ERROR", "Received an invalid role from the server.");
  }
  return {
    id: asString(payload.id),
    name: asString(payload.name),
    description: asString(payload.description),
    permissionRefs: asArray(payload.permissions).filter(
      (reference): reference is string => typeof reference === "string",
    ),
    userCount:
      typeof payload.userCount === "number" && Number.isFinite(payload.userCount)
        ? payload.userCount
        : null,
    createdAt: asString(payload.createdAt),
    updatedAt: asString(payload.updatedAt),
    ...(Array.isArray(payload.allowedActions)
      ? {
          allowedActions: payload.allowedActions.filter(
            (action): action is string => typeof action === "string",
          ),
        }
      : {}),
  };
}

/** A role's name, description and complete permission set (permission codes). */
export function buildRolePayload(formValues: RoleFormValues) {
  return {
    name: formValues.name.trim(),
    description: formValues.description.trim(),
    permissions: formValues.permissionIds,
  };
}

/**
 * Every role has one scope, system or project, which its permissions must match; the form has no
 * scope field, so it follows from the permissions chosen.
 */
async function readRoleScope(permissionCodes: readonly string[]): Promise<string> {
  const catalogue = await apiRequest("/permissions");
  const scopes = new Set(
    permissionCodes.map((code) => {
      const entry = asArray(catalogue)
        .filter(isObject)
        .find((candidate) => candidate.code === code);
      return asString(entry?.scope);
    }),
  );
  const [scope] = scopes;
  if (scopes.size !== 1 || !scope) {
    const message =
      "Choose permissions of one kind: either system permissions or project permissions.";
    throw new AppError("VALIDATION_ERROR", message, undefined, { permissions: message });
  }
  return scope;
}

export async function fetchRoles(): Promise<Role[]> {
  return (await fetchAllItems(ROLES_PATH)).map((entry) => normalizeRole(entry));
}

export async function createRole(formValues: RoleFormValues): Promise<Role> {
  const scope = await readRoleScope(formValues.permissionIds);
  return normalizeRole(
    await apiRequest(ROLES_PATH, {
      method: "POST",
      body: { ...buildRolePayload(formValues), scope },
    }),
  );
}

/** `PATCH /roles/{id}` changes the description and permissions; a role's name is fixed. */
export async function updateRole(roleId: string, formValues: RoleFormValues): Promise<Role> {
  const { record, version } = await fetchVersioned(rolePath(roleId));
  const { name, description, permissions } = buildRolePayload(formValues);
  if (name !== asString(record.name)) throw notSupported("Renaming a role");
  return normalizeRole(
    await updateVersioned(rolePath(roleId), { description, permissions }, { version }),
  );
}

export async function deleteRole(roleId: string): Promise<void> {
  await apiRequest(rolePath(roleId), { method: "DELETE" });
}
