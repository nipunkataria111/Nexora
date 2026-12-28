/** `PermissionResponse`: one entry of the global permission catalogue (read-only on the backend). */
export interface Permission {
  id: string;
  /** Stable identifier, e.g. what an access check would use. */
  code: string;
  name: string;
  description: string;
  /** Backend grouping. Empty when the backend sends none. */
  category: string;
}

/** `ApplicationRoleResponse`. */
export interface Role {
  id: string;
  name: string;
  description: string;
  /**
   * `permissions` as the backend returns it: permission **codes**. They are still resolved
   * against the catalogue (see `resolvePermissionRefs`, which also accepts ids and names) so an
   * entry the catalogue doesn't know is shown rather than dropped.
   */
  permissionRefs: string[];
  /** Users holding the role in any project; `null` when the backend doesn't send a count. */
  userCount: number | null;
  createdAt: string;
  updatedAt: string;
  /** The actions the signed-in user may take on THIS role, as the backend decided (absent: not reported). */
  allowedActions?: string[];
}

/** `UserProjectAccessResponse`: the roles a user holds in one project. */
export interface UserProjectAccess {
  projectId: string;
  roleNames: string[];
}

/** `ApplicationUserResponse`. */
export interface ApplicationUserRecord {
  subject: string;
  email: string;
  displayName: string;
  /** `PendingApproval`, `Approved`, `Rejected` or `Disabled` (see `userLifecycle`). */
  status: string;
  /** Backend's effective administrator flag for this account. */
  isAdmin: boolean;
  /** The actions the signed-in user may take on THIS account, as the backend decided (absent: not reported). */
  allowedActions?: string[];
  /** Why an administrator rejected or disabled the account, when they said. */
  statusReason: string | null;
  createdAt: string;
  lastLoginAt: string;
  approvedBy: string | null;
  approvedAt: string | null;
  projects: UserProjectAccess[];
}

/** A change an administrator can make to a user's account status. */
export type UserStatusChange =
  | { kind: "approve" }
  | { kind: "reject"; reason: string }
  | { kind: "disable"; reason: string }
  | { kind: "enable" };

export type UserStatusChangeKind = UserStatusChange["kind"];

/** A user's roles in one project, from `AdminUserRoles` (role objects, so they carry ids). */
export interface ProjectRoleAssignment {
  projectId: string;
  roles: Role[];
}

export interface RoleFormValues {
  name: string;
  description: string;
  /** Catalogue ids: what `CreateApplicationRoleRequest.permissions` takes. */
  permissionIds: string[];
}

export type RoleFormField = keyof RoleFormValues;

export type RoleFieldErrors = Partial<Record<RoleFormField, string>>;
