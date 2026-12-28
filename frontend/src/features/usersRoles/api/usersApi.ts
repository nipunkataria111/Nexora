import { apiRequest } from "../../../api/apiClient";
import { toUserAddress } from "../../../api/backendLimits";
import { fetchAllItems } from "../../../api/pagination";
import { AppError } from "../../../errors";
import { asArray, asString, isObject } from "../../../utils/guards";
import type { ApplicationUserRecord, UserProjectAccess, UserStatusChange } from "../types";

const USERS_PATH = "/admin/users";

function userPath(subject: string, suffix = ""): string {
  return `${USERS_PATH}/${encodeURIComponent(subject)}${suffix}`;
}

/** A membership (`{ projectId, roles }`) → the roles the user holds in that project. */
function normalizeProjectAccess(payload: unknown): UserProjectAccess | null {
  if (!isObject(payload) || !asString(payload.projectId)) return null;
  return {
    projectId: asString(payload.projectId),
    roleNames: asArray(payload.roles)
      .map((role) => (isObject(role) ? asString(role.name) : asString(role)))
      .filter(Boolean),
  };
}

/** The backend's statuses as the screens name them (see `userLifecycle`). */
const STATUS_NAMES: Readonly<Record<string, string>> = {
  pending: "PendingApproval",
  approved: "Approved",
  rejected: "Rejected",
  disabled: "Disabled",
};

/**
 * A user (`{ id, displayName, email, status, statusReason, systemRoles, createdAt, lastLoginAt }`),
 * with their memberships. The id is the only key the user endpoints accept.
 */
export function normalizeApplicationUserRecord(
  payload: unknown,
  memberships: unknown[] = [],
): ApplicationUserRecord {
  if (!isObject(payload) || !asString(payload.id)) {
    throw new AppError("UNKNOWN_ERROR", "Received an invalid user from the server.");
  }
  const status = asString(payload.status);
  return {
    subject: asString(payload.id),
    email: toUserAddress(payload.email, asString(payload.id)),
    displayName: asString(payload.displayName),
    status: STATUS_NAMES[status.toLowerCase()] ?? status,
    isAdmin: payload.isPlatformAdmin === true,
    ...(Array.isArray(payload.allowedActions)
      ? {
          allowedActions: payload.allowedActions.filter(
            (action): action is string => typeof action === "string",
          ),
        }
      : {}),
    statusReason: asString(payload.statusReason) || null,
    createdAt: asString(payload.createdAt),
    lastLoginAt: asString(payload.lastLoginAt),
    approvedBy: null,
    approvedAt: null,
    projects: memberships
      .map((membership) => normalizeProjectAccess(membership))
      .filter((access): access is UserProjectAccess => access !== null),
  };
}

async function fetchMemberships(userId: string, signal?: AbortSignal): Promise<unknown[]> {
  const payload = await apiRequest(userPath(userId, "/memberships"), { signal });
  return isObject(payload) ? asArray(payload.items) : [];
}

/**
 * Every person (service accounts are left out), each with their memberships (one more request per
 * user: the list doesn't include them). This screen searches, filters and pages in memory.
 */
export async function fetchApplicationUsers(): Promise<ApplicationUserRecord[]> {
  const users = (await fetchAllItems(USERS_PATH))
    .filter(isObject)
    .filter((user) => user.kind !== "service");
  return Promise.all(
    users.map(async (user) =>
      normalizeApplicationUserRecord(user, await fetchMemberships(asString(user.id))),
    ),
  );
}

/**
 * `POST /admin/users/{id}/approve | reject | disable | enable` answers `{ id, status }`, so the
 * updated user is read again. Reject and disable take an optional reason.
 */
export async function applyUserStatusChange(
  subject: string,
  change: UserStatusChange,
): Promise<ApplicationUserRecord> {
  const path = userPath(subject, `/${change.kind}`);
  const options =
    change.kind === "reject" || change.kind === "disable"
      ? {
          method: "POST" as const,
          body: change.reason.trim() ? { reason: change.reason.trim() } : {},
        }
      : { method: "POST" as const };
  await apiRequest(path, options);
  const [user, memberships] = await Promise.all([
    apiRequest(userPath(subject)),
    fetchMemberships(subject),
  ]);
  return normalizeApplicationUserRecord(user, memberships);
}

/** Ids of the projects the user belongs to. */
export async function fetchUserProjectIds(
  subject: string,
  signal?: AbortSignal,
): Promise<string[]> {
  return (await fetchMemberships(subject, signal))
    .map((membership) => (isObject(membership) ? asString(membership.projectId) : ""))
    .filter(Boolean);
}

/**
 * `PUT /admin/users/{u}/projects/{p}` is the administrator's onboarding call: it adds the user to
 * any project with these roles (keeping the ones already held), even while the account is still
 * pending approval and without the administrator being a member of that project. That is what lets
 * an administrator put a new user in a project first and approve the account afterwards.
 */
export async function addUserToProject(
  subject: string,
  projectId: string,
  roleIds: readonly string[],
): Promise<void> {
  await apiRequest(userPath(subject, `/projects/${encodeURIComponent(projectId)}`), {
    method: "PUT",
    body: { roleIds: [...new Set(roleIds)] },
  });
}

/** `DELETE /admin/users/{u}/projects/{p}`: the administrator's counterpart of `addUserToProject`. */
export async function removeUserFromProject(subject: string, projectId: string): Promise<void> {
  await apiRequest(userPath(subject, `/projects/${encodeURIComponent(projectId)}`), {
    method: "DELETE",
  });
}
