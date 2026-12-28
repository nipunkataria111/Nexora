export interface SessionUser {
  /** Stable user key; the backend identifies users by email. */
  id: string;
  name: string;
  email: string;
  /** Empty until the backend reports a role (see docs/backend-api-gap-analysis.md §1.2). */
  roleLabel: string;
  /** Backend IsAdmin flag; used to distinguish admin identities in the UI. */
  isAdmin: boolean;
  /** Projects and role names already assigned to this account, as reported by /auth/status. */
  assignedProjects: { projectId: string; roleNames: string[] }[];
}

export type SessionStatus =
  | "idle"
  | "loading"
  | "authenticated"
  | "unauthenticated"
  /** Signed in with Entra ID, but an administrator hasn't approved the account yet. */
  | "not_approved"
  /** The session couldn't be checked (network or server error): not a reason to sign out. */
  | "unavailable";
