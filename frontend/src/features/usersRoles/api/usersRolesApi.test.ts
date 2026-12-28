import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { server } from "../../../test/server";
import { normalizePermission } from "./permissionsApi";
import { buildRolePayload, createRole, normalizeRole, updateRole } from "./rolesApi";
import { fetchUserProjectRoles, removeUserProjectRole } from "./userRolesApi";
import {
  addUserToProject,
  applyUserStatusChange,
  fetchApplicationUsers,
  normalizeApplicationUserRecord,
  removeUserFromProject,
} from "./usersApi";

describe("normalizers", () => {
  it("reads the fields the contract defines and nothing else", () => {
    expect(
      normalizePermission({
        code: "a.b",
        scope: "project",
        description: "D",
        category: " Cat ",
        extra: 1,
      }),
    ).toEqual({ id: "a.b", code: "a.b", name: "a.b", description: "D", category: "Cat" }); // a permission is identified, and named, by its code
    expect(
      normalizeRole({
        id: "r1",
        name: "R",
        permissions: ["p1", 3, null],
        userCount: 4,
        createdAt: "t",
        updatedAt: "u",
      }),
    ).toEqual({
      id: "r1",
      name: "R",
      description: "",
      permissionRefs: ["p1"],
      userCount: 4,
      createdAt: "t",
      updatedAt: "u",
    });
  });

  it("treats a missing or non-numeric role userCount as unknown, not zero", () => {
    expect(normalizeRole({ id: "r1", name: "R" }).userCount).toBeNull();
    expect(normalizeRole({ id: "r1", name: "R", userCount: "3" }).userCount).toBeNull();
    expect(normalizeRole({ id: "r1", name: "R", userCount: 0 }).userCount).toBe(0);
  });

  it("reads the status reason the backend gives for a rejected or disabled user", () => {
    const user = normalizeApplicationUserRecord({
      id: "s1",
      status: "disabled",
      statusReason: "Left the company",
    });
    expect(user.statusReason).toBe("Left the company");
    expect(normalizeApplicationUserRecord({ id: "s1" }).statusReason).toBeNull();
  });

  it("keeps nullable user fields as null and drops projects without an id", () => {
    const user = normalizeApplicationUserRecord(
      { id: "s1", email: "a@b.c", displayName: null, status: "approved", isPlatformAdmin: false },
      [{ projectId: "p", roles: [{ id: "r", name: "Dev" }, 4] }, { roles: ["x"] }],
    );
    expect(user.displayName).toBe("");
    expect(user.isAdmin).toBe(false);
    expect(user.approvedBy).toBeNull();
    expect(user.projects).toEqual([{ projectId: "p", roleNames: ["Dev"] }]); // a membership without a project id is dropped
  });

  it("rejects records that cannot be addressed (no id / no subject)", () => {
    expect(() => normalizePermission({ name: "x" })).toThrow("invalid permission");
    expect(() => normalizeRole(null)).toThrow("invalid role");
    expect(() => normalizeApplicationUserRecord({ email: "a@b.c" })).toThrow("invalid user");
  });
});

describe("request shapes", () => {
  it("sends role permissions as catalogue codes in the create/update body (the scope follows from them)", async () => {
    const bodies: unknown[] = [];
    server.use(
      http.get("*/api/permissions", () =>
        HttpResponse.json([
          { code: "p1", scope: "project", category: "c", description: "" },
          { code: "p2", scope: "project", category: "c", description: "" },
        ]),
      ),
      http.post("*/api/roles", async ({ request }) => {
        bodies.push(await request.json());
        return HttpResponse.json({ id: "new", name: "N" }, { status: 201 });
      }),
      http.get("*/api/roles/:roleId", () =>
        HttpResponse.json({ id: "r", name: "N" }, { headers: { ETag: '"1"' } }),
      ),
      http.patch("*/api/roles/:roleId", async ({ request }) => {
        bodies.push(await request.json());
        return HttpResponse.json({ id: "r", name: "N" });
      }),
    );
    const values = { name: "  N ", description: " d ", permissionIds: ["p1", "p2"] };
    await createRole(values);
    await updateRole("r", values);
    expect(buildRolePayload(values)).toEqual({
      name: "N",
      description: "d",
      permissions: ["p1", "p2"],
    });
    expect(bodies).toEqual([
      { name: "N", description: "d", permissions: ["p1", "p2"], scope: "project" },
      { description: "d", permissions: ["p1", "p2"] }, // an update never renames or re-scopes a role
    ]);
  });

  it("encodes path segments, since subjects are opaque identifiers", async () => {
    const urls: string[] = [];
    server.events.on("request:start", ({ request }) =>
      urls.push(`${request.method} ${new URL(request.url).pathname}`),
    );
    server.use(
      http.get("*/api/admin/users/:subject/memberships", () => HttpResponse.json({ items: [] })),
      http.delete(
        "*/api/admin/users/:subject/projects/:projectId/roles/:roleId",
        () => new HttpResponse(null),
      ),
      http.put("*/api/admin/users/:subject/projects/:projectId", () => new HttpResponse(null)),
      http.delete("*/api/admin/users/:subject/projects/:projectId", () => new HttpResponse(null)),
    );
    await fetchUserProjectRoles("a/b+c", "proj 1");
    await removeUserProjectRole("a/b+c", "proj 1", "role-1");
    await addUserToProject("a/b+c", "proj 1", ["role-1"]);
    await removeUserFromProject("a/b+c", "proj 1");
    server.events.removeAllListeners();

    expect(urls).toEqual([
      "GET /api/admin/users/a%2Fb%2Bc/memberships",
      "DELETE /api/admin/users/a%2Fb%2Bc/projects/proj%201/roles/role-1",
      "PUT /api/admin/users/a%2Fb%2Bc/projects/proj%201",
      "DELETE /api/admin/users/a%2Fb%2Bc/projects/proj%201",
    ]);
  });

  it("adds the user to a project with { roleIds } on the administrator onboarding endpoint", async () => {
    const calls: { path: string; body: unknown }[] = [];
    server.use(
      http.put("*/api/admin/users/:subject/projects/:projectId", async ({ request }) => {
        calls.push({ path: new URL(request.url).pathname, body: await request.json() });
        return new HttpResponse(null, { status: 204 });
      }),
    );
    await addUserToProject("s", "p2", ["r1", "r2", "r1"]);
    expect(calls).toEqual([
      { path: "/api/admin/users/s/projects/p2", body: { roleIds: ["r1", "r2"] } },
    ]);
  });

  it("posts each status change to its own endpoint; reject and disable always carry a JSON body", async () => {
    const calls: { path: string; body: unknown }[] = [];
    server.use(
      http.post("*/api/admin/users/:subject/:action", async ({ request, params }) => {
        const text = await request.text();
        calls.push({ path: String(params.action), body: text ? JSON.parse(text) : undefined });
        return HttpResponse.json({ id: String(params.subject), status: "approved" });
      }),
      http.get("*/api/admin/users/:subject", ({ params }) =>
        HttpResponse.json({
          id: String(params.subject),
          kind: "user",
          status: "approved",
          displayName: "A",
        }),
      ),
      http.get("*/api/admin/users/:subject/memberships", () => HttpResponse.json({ items: [] })),
    );
    await applyUserStatusChange("a/b", { kind: "approve" });
    await applyUserStatusChange("a/b", { kind: "enable" });
    await applyUserStatusChange("a/b", { kind: "reject", reason: "  Not on the team " });
    await applyUserStatusChange("a/b", { kind: "disable", reason: "   " });
    expect(calls).toEqual([
      { path: "approve", body: undefined },
      { path: "enable", body: undefined },
      { path: "reject", body: { reason: "Not on the team" } },
      { path: "disable", body: {} },
    ]);
  });

  it("lists every user from the unpaged array without a status filter", async () => {
    const users = await fetchApplicationUsers();
    expect(users.length).toBeGreaterThan(0);
    expect(users[0]).toHaveProperty("subject");
  });
});
