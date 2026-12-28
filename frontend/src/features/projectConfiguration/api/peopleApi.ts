import { toUserAddress } from "../../../api/backendLimits";
import { fetchAllItems } from "../../../api/pagination";
import { asString, isObject } from "../../../utils/guards";
import type { ApplicationUser, FunctionalRole } from "../types";

const APPROVED_STATUS = "approved";
/** Accounts of API keys: listed with the users, but not people to pick. */
const SERVICE_KIND = "service";

/** A user (`{ id, displayName, email, status }`) → picker entry, keyed by their address. */
export function normalizeApplicationUser(payload: unknown): ApplicationUser | null {
  if (!isObject(payload) || !asString(payload.id)) return null;
  const email = toUserAddress(payload.email, asString(payload.id));
  return {
    subject: asString(payload.id),
    email,
    displayName: asString(payload.displayName) || email,
  };
}

/** Approved users, for the people pickers (`GET /admin/users`, needs `user:read`). */
export async function fetchApprovedUsers(): Promise<ApplicationUser[]> {
  const users = await fetchAllItems("/admin/users");
  return users
    .filter(
      (user) =>
        isObject(user) &&
        asString(user.status).toLowerCase() === APPROVED_STATUS &&
        asString(user.kind) !== SERVICE_KIND,
    )
    .map(normalizeApplicationUser)
    .filter((user): user is ApplicationUser => user !== null)
    .sort((first, second) => first.displayName.localeCompare(second.displayName));
}

/** Functional role names for project members: the backend's project roles (`GET /roles`). */
export async function fetchFunctionalRoles(): Promise<FunctionalRole[]> {
  const roles = await fetchAllItems("/roles?scope=project");
  const roleNames = roles
    .map((role) => (isObject(role) ? asString(role.name).trim() : ""))
    .filter(Boolean);
  return [...new Set(roleNames)];
}

/** "Name (email)", as the project manager picker shows each user. */
export function describeUser(user: Pick<ApplicationUser, "displayName" | "email">): string {
  return user.displayName && user.displayName !== user.email
    ? `${user.displayName} (${user.email})`
    : user.email;
}
