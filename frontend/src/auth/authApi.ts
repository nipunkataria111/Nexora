import { apiRequest } from "../api/apiClient";
import { toUserAddress } from "../api/backendLimits";
import { AppError } from "../errors";
import { asArray, asString, isObject } from "../utils/guards";
import type { SignedInIdentity } from "./identityProvider";
import type { SessionUser } from "./types";

const APPROVED_STATUS = "approved";

/** The account exists but an administrator hasn't approved it (or rejected it). */
export class AccountNotApprovedError extends Error {
  constructor(readonly approvalMessage: string) {
    super(approvalMessage);
    this.name = "AccountNotApprovedError";
  }
}

/** Why an account that isn't approved can't use the app (`MeOut.status`). */
const NOT_APPROVED_MESSAGES: Readonly<Record<string, string>> = {
  pending: "Your account is waiting for an administrator to approve it.",
  rejected: "Your account request was rejected. Contact an administrator.",
  disabled: "Your account is disabled. Contact an administrator.",
};

/**
 * `GET /me` → the signed-in user: `userId`, `status`, `displayName`, `systemRoles` and
 * `memberships` (`projectId`, `roles`, `permissions`). The backend returns no e-mail address, so
 * it comes from the Microsoft sign-in.
 */
export function normalizeSessionUser(payload: unknown, identity: SignedInIdentity): SessionUser {
  if (!isObject(payload)) {
    throw new AppError("UNKNOWN_ERROR", "Received an invalid session from the server.", payload);
  }
  const status = asString(payload.status).toLowerCase();
  if (status !== APPROVED_STATUS) {
    throw new AccountNotApprovedError(
      NOT_APPROVED_MESSAGES[status] ?? NOT_APPROVED_MESSAGES.pending,
    );
  }
  const userId = asString(payload.userId);
  if (!userId) {
    throw new AppError("UNKNOWN_ERROR", "Received an invalid session from the server.", payload);
  }
  const assignedProjects = asArray(payload.memberships)
    .filter(isObject)
    .map((membership) => ({
      projectId: asString(membership.projectId),
      roleNames: asArray(membership.roles).filter(
        (role): role is string => typeof role === "string",
      ),
    }))
    .filter((membership) => membership.projectId);
  // The backend says whether this account administers the platform; role names are only ever shown, never decided on.
  const isAdmin = payload.isPlatformAdmin === true;
  const assignedRoleNames = [...new Set(assignedProjects.flatMap((project) => project.roleNames))];
  const reportedName = asString(payload.displayName);
  const email = identity.email || toUserAddress("", userId);

  return {
    id: userId,
    // "unknown" is what the backend stores when the sign-in carried no name.
    name: (reportedName === "unknown" ? "" : reportedName) || identity.name || email,
    email,
    roleLabel: isAdmin ? "Administrator" : assignedRoleNames.join(", "),
    isAdmin,
    assignedProjects,
  };
}

/** The signed-in user. What they may do is asked separately (`GET /me/capabilities`). */
export interface LoadedSession {
  user: SessionUser;
}

/** `GET /me` is also what creates a new user's account, pending an administrator's approval. */
export async function fetchSession(identity: SignedInIdentity): Promise<LoadedSession> {
  const payload = await apiRequest("/me");
  const user = normalizeSessionUser(payload, identity);
  return { user };
}
