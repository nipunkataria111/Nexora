import { http, HttpResponse } from "msw";
import {
  API_PREFIX,
  conflictProblem,
  notFoundProblem,
  nowIso,
  readJsonBody,
  readString,
  readStringList,
  validationProblem,
} from "./mockHttp";
import { MOCK_PRIMARY_PROJECT_ID } from "./projectsMockData";

/** The catalogue the mock backend serves, in the real shape (`{ code, scope, category, description }`): a small catalogue for tests. */
export const MOCK_PERMISSIONS = [
  ["users.read", "View users", "See the user list and each user's access", "Users"],
  ["users.approve", "Approve users", "Approve accounts waiting for access", "Users"],
  ["roles.read", "View roles", "See roles and the permissions they grant", "Roles"],
  ["roles.write", "Manage roles", "Create, change and delete roles", "Roles"],
  ["projects.read", "View projects", "See projects and their members", "Projects"],
].map(([code, name, description, category], permissionIndex) => ({
  id: `9b4d0000-0000-4000-8000-00000000000${permissionIndex + 1}`,
  code,
  name,
  description,
  category,
  scope: "project",
}));

export interface MockRole {
  id: string;
  name: string;
  description: string;
  /** Permission codes, as the backend returns them. */
  permissions: string[];
  createdAt: string;
  updatedAt: string;
}

/** `ApplicationRoleResponse`s; their names are the functional roles members can have. */
function seedRoles(): MockRole[] {
  return [
    ["Business Analyst", ["projects.read"]],
    ["Developer", ["projects.read"]],
    ["Product Owner", ["projects.read", "users.read"]],
    ["Project Manager", ["projects.read", "users.read", "users.approve"]],
    ["QA Engineer", []],
  ].map(([name, codes], roleIndex) => ({
    id: `5a3c0000-0000-4000-8000-00000000000${roleIndex + 1}`,
    name: name as string,
    description: `${name} on a project`,
    permissions: codes as string[],
    createdAt: "2026-08-01T09:00:00Z",
    updatedAt: "2026-08-01T09:00:00Z",
  }));
}

export const MOCK_ROLES = seedRoles();
export const MOCK_ROLE_IDS = {
  businessAnalyst: MOCK_ROLES[0].id,
  developer: MOCK_ROLES[1].id,
  productOwner: MOCK_ROLES[2].id,
  projectManager: MOCK_ROLES[3].id,
  qaEngineer: MOCK_ROLES[4].id,
};

interface MockUser {
  subject: string;
  email: string;
  displayName: string;
  status: string;
  createdAt: string;
  lastLoginAt: string;
  approvedBy: string | null;
  approvedAt: string | null;
  statusReason: string | null;
}

/** `ApplicationUserResponse`s: approved users plus one awaiting approval (never a manager). */
function seedUsers(): MockUser[] {
  return [
    { email: "sara.kim@example.com", displayName: "Sara Kim", status: "Approved" },
    { email: "david.chen@example.com", displayName: "David Chen", status: "Approved" },
    { email: "raj.patel@example.com", displayName: "Raj Patel", status: "Approved" },
    { email: "lena.ortiz@example.com", displayName: "Lena Ortiz", status: "Approved" },
    { email: "omar.haddad@example.com", displayName: "Omar Haddad", status: "Approved" },
    { email: "mo.ali@example.com", displayName: "Mo Ali", status: "Approved" },
    { email: "new.joiner@example.com", displayName: "New Joiner", status: "PendingApproval" },
  ].map((user) => ({
    ...user,
    subject: `subject-${user.email.split("@")[0]}`,
    createdAt: "2026-08-01T09:00:00Z",
    lastLoginAt: "2026-10-20T09:00:00Z",
    approvedBy: user.status === "Approved" ? "admin@example.com" : null,
    approvedAt: user.status === "Approved" ? "2026-08-02T09:00:00Z" : null,
    statusReason: null,
  }));
}

export const MOCK_USERS = seedUsers();
export const MOCK_USER_SUBJECTS = {
  sara: "subject-sara.kim",
  david: "subject-david.chen",
  joiner: "subject-new.joiner",
};

/** subject → projectId → role ids: what `AdminUserRoles` reads and writes. */
type MockAssignments = Map<string, Map<string, string[]>>;

function seedAssignments(): MockAssignments {
  return new Map([
    [MOCK_USER_SUBJECTS.sara, new Map([[MOCK_PRIMARY_PROJECT_ID, [MOCK_ROLE_IDS.developer]]])],
    [
      MOCK_USER_SUBJECTS.david,
      new Map([[MOCK_PRIMARY_PROJECT_ID, [MOCK_ROLE_IDS.productOwner, MOCK_ROLE_IDS.qaEngineer]]]),
    ],
  ]);
}

let roles = seedRoles();
let users = seedUsers();
let assignments = seedAssignments();

export function resetAdminMockDatabase(): void {
  roles = seedRoles();
  users = seedUsers();
  assignments = seedAssignments();
}

function roleName(roleId: string): string {
  return roles.find((role) => role.id === roleId)?.name ?? roleId;
}

const BACKEND_STATUS: Record<string, string> = {
  Approved: "approved",
  PendingApproval: "pending",
  Rejected: "rejected",
  Disabled: "disabled",
};

const paged = (items: unknown[]) =>
  HttpResponse.json({ items, page: { limit: 200, nextCursor: null } });
const etag = (role: MockRole) => `"${role.updatedAt}"`;

/** `GET /roles` entries: `{ id, name, scope, description, builtIn, permissions (codes), createdAt }` (+ a user count for the screens). */
function toRoleResponse(role: MockRole) {
  const holders = [...assignments].filter(([, projects]) =>
    [...projects.values()].some((roleIds) => roleIds.includes(role.id)),
  );
  return { ...role, scope: "project", builtIn: false, userCount: holders.length };
}

/** `GET /admin/users` entries. */
function toUserResponse(user: MockUser) {
  return {
    id: user.subject,
    kind: "user",
    displayName: user.displayName,
    email: user.email,
    status: BACKEND_STATUS[user.status] ?? user.status.toLowerCase(),
    statusReason: user.statusReason,
    systemRoles: [],
    isPlatformAdmin: false,
    createdAt: user.createdAt,
    lastLoginAt: user.lastLoginAt,
  };
}

/** `GET /admin/users/{id}/memberships` entries. */
function toMemberships(subject: string) {
  return [...(assignments.get(subject) ?? new Map<string, string[]>())].map(
    ([projectId, roleIds]) => ({
      projectId,
      projectName: projectId,
      projectStatus: "active",
      status: "active",
      roles: roleIds.map((roleId) => ({ id: roleId, name: roleName(roleId) })),
      addedAt: "2026-08-01T09:00:00Z",
    }),
  );
}

const hasUser = (subject: string) => users.some((user) => user.subject === subject);

function isDuplicateRoleName(name: string, exceptRoleId: string | null): boolean {
  return roles.some(
    (role) => role.id !== exceptRoleId && role.name.toLowerCase() === name.toLowerCase(),
  );
}

/** Approve, enable, reject or disable: sets the status and answers `{ id, status }`, as the backend does. */
function changeUserStatus(subject: string, status: string, reason: string | null) {
  const user = users.find((candidate) => candidate.subject === subject);
  if (!user) return notFoundProblem();
  const isApproved = status === "Approved";
  Object.assign(user, {
    status,
    statusReason: reason,
    approvedBy: "admin@example.com",
    approvedAt: isApproved ? nowIso() : null,
  });
  return HttpResponse.json({ id: user.subject, status: BACKEND_STATUS[status] });
}

export const adminHandlers = [
  http.get(`${API_PREFIX}/permissions`, () =>
    HttpResponse.json(
      MOCK_PERMISSIONS.map(({ code, scope, category, description }) => ({
        code,
        scope,
        category,
        description,
      })),
    ),
  ),

  http.get(`${API_PREFIX}/roles`, () => paged(roles.map(toRoleResponse))),
  http.get(`${API_PREFIX}/roles/:roleId`, ({ params }) => {
    const role = roles.find((candidate) => candidate.id === params.roleId);
    return role
      ? HttpResponse.json(toRoleResponse(role), { headers: { ETag: etag(role) } })
      : notFoundProblem();
  }),
  http.post(`${API_PREFIX}/roles`, async ({ request }) => {
    const body = await readJsonBody(request);
    const name = readString(body, "name");
    if (!name) return validationProblem({ name: "The Name field is required." });
    if (isDuplicateRoleName(name, null)) return conflictProblem(`A role named "${name}" exists.`);
    const timestamp = nowIso();
    const role: MockRole = {
      id: crypto.randomUUID(),
      name,
      description: readString(body, "description"),
      permissions: readStringList(body, "permissions"),
      createdAt: timestamp,
      updatedAt: timestamp,
    };
    roles.push(role);
    return HttpResponse.json(toRoleResponse(role), { status: 201, headers: { ETag: etag(role) } });
  }),
  http.patch(`${API_PREFIX}/roles/:roleId`, async ({ params, request }) => {
    const role = roles.find((candidate) => candidate.id === params.roleId);
    if (!role) return notFoundProblem();
    const body = await readJsonBody(request);
    Object.assign(role, {
      description: typeof body.description === "string" ? body.description : role.description,
      permissions: Array.isArray(body.permissions)
        ? readStringList(body, "permissions")
        : role.permissions,
      updatedAt: nowIso(),
    });
    return HttpResponse.json(toRoleResponse(role), { headers: { ETag: etag(role) } });
  }),
  http.delete(`${API_PREFIX}/roles/:roleId`, ({ params }) => {
    if (!roles.some((role) => role.id === params.roleId)) return notFoundProblem();
    roles = roles.filter((role) => role.id !== params.roleId);
    assignments.forEach((projects) =>
      projects.forEach((roleIds, projectId) =>
        projects.set(
          projectId,
          roleIds.filter((roleId) => roleId !== params.roleId),
        ),
      ),
    );
    return new HttpResponse(null, { status: 204 });
  }),

  http.get(`${API_PREFIX}/admin/users`, () => paged(users.map(toUserResponse))),
  http.get(`${API_PREFIX}/admin/users/:subject`, ({ params }) => {
    const user = users.find((candidate) => candidate.subject === params.subject);
    return user
      ? HttpResponse.json({ ...toUserResponse(user), identities: [] })
      : notFoundProblem();
  }),
  http.get(`${API_PREFIX}/admin/users/:subject/memberships`, ({ params }) => {
    if (!hasUser(String(params.subject))) return notFoundProblem();
    return HttpResponse.json({ items: toMemberships(String(params.subject)) });
  }),
  http.post(`${API_PREFIX}/admin/users/:subject/approve`, ({ params }) =>
    changeUserStatus(String(params.subject), "Approved", null),
  ),
  http.post(`${API_PREFIX}/admin/users/:subject/enable`, ({ params }) =>
    changeUserStatus(String(params.subject), "Approved", null),
  ),
  http.post(`${API_PREFIX}/admin/users/:subject/reject`, async ({ params, request }) =>
    changeUserStatus(
      String(params.subject),
      "Rejected",
      readString(await readJsonBody(request), "reason") || null,
    ),
  ),
  http.post(`${API_PREFIX}/admin/users/:subject/disable`, async ({ params, request }) =>
    changeUserStatus(
      String(params.subject),
      "Disabled",
      readString(await readJsonBody(request), "reason") || null,
    ),
  ),
  http.put(
    `${API_PREFIX}/admin/users/:subject/projects/:projectId`,
    async ({ params, request }) => {
      const subject = String(params.subject);
      if (!hasUser(subject)) return notFoundProblem();
      const body = await readJsonBody(request);
      const projectId = String(params.projectId);
      // One transaction: an unknown role rejects the whole request, and nothing is added.
      const requestedRoleIds = [...new Set(readStringList(body, "roleIds"))];
      if (requestedRoleIds.some((roleId) => !roles.some((role) => role.id === roleId))) {
        return validationProblem({ roleIds: "every roleId must be an existing project role" });
      }
      const userProjects = assignments.get(subject) ?? new Map<string, string[]>();
      const heldRoleIds = userProjects.get(projectId) ?? [];
      userProjects.set(projectId, [
        ...heldRoleIds,
        ...requestedRoleIds.filter((roleId) => !heldRoleIds.includes(roleId)),
      ]);
      assignments.set(subject, userProjects);
      return new HttpResponse(null, { status: 204 });
    },
  ),
  http.delete(`${API_PREFIX}/admin/users/:subject/projects/:projectId`, ({ params }) => {
    const userProjects = assignments.get(String(params.subject));
    if (!userProjects?.delete(String(params.projectId))) return notFoundProblem();
    return new HttpResponse(null, { status: 204 });
  }),
  http.delete(
    `${API_PREFIX}/admin/users/:subject/projects/:projectId/roles/:roleId`,
    ({ params }) => {
      const userProjects = assignments.get(String(params.subject));
      const roleIds = userProjects?.get(String(params.projectId));
      if (!userProjects || !roleIds?.includes(String(params.roleId))) return notFoundProblem();
      userProjects.set(
        String(params.projectId),
        roleIds.filter((roleId) => roleId !== params.roleId),
      );
      return new HttpResponse(null, { status: 204 });
    },
  ),
];
