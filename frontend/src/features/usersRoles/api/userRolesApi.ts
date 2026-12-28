import { apiRequest } from "../../../api/apiClient";
import { AppError } from "../../../errors";
import { asArray, isObject } from "../../../utils/guards";
import type { Role } from "../types";
import { fetchRoles, normalizeRole } from "./rolesApi";

/**
 * The user's roles in the project (`{ id, name }` each); [] when not a member. Read from the
 * administrator's view of the user's memberships (`GET /admin/users/{u}/memberships`), so it works
 * for a project the administrator is not a member of.
 */
export async function fetchMemberRoleEntries(
  userId: string,
  projectId: string,
  signal?: AbortSignal,
): Promise<unknown[]> {
  try {
    const payload = await apiRequest(`/admin/users/${encodeURIComponent(userId)}/memberships`, {
      signal,
    });
    const membership = (isObject(payload) ? asArray(payload.items) : [])
      .filter(isObject)
      .find((candidate) => candidate.projectId === projectId);
    return membership ? asArray(membership.roles) : [];
  } catch (requestError) {
    if (requestError instanceof AppError && requestError.code === "NOT_FOUND") return [];
    throw requestError;
  }
}

/** The user's roles in that project, with the details the role list holds. */
export async function fetchUserProjectRoles(
  subject: string,
  projectId: string,
  signal?: AbortSignal,
): Promise<Role[]> {
  const held = (await fetchMemberRoleEntries(subject, projectId, signal)).map(normalizeRole);
  if (held.length === 0) return held;
  const allRoles = await fetchRoles().catch(() => []);
  return held.map((role) => allRoles.find((candidate) => candidate.id === role.id) ?? role);
}

/** Removes one role. Roles are assigned with `addUserToProject`, several at once. */
export async function removeUserProjectRole(
  subject: string,
  projectId: string,
  roleId: string,
): Promise<void> {
  const project = encodeURIComponent(projectId);
  await apiRequest(
    `/admin/users/${encodeURIComponent(subject)}/projects/${project}/roles/${encodeURIComponent(roleId)}`,
    { method: "DELETE" },
  );
}
