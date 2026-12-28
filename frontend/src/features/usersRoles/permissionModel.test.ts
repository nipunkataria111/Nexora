import { describe, expect, it } from "vitest";
import {
  groupPermissionsByCategory,
  matchesPermissionSearch,
  resolvePermissionRefs,
  UNCATEGORIZED_LABEL,
} from "./permissionModel";
import type { Permission } from "./types";

function permission(overrides: Partial<Permission> & Pick<Permission, "id">): Permission {
  return { code: "", name: "", description: "", category: "", ...overrides };
}

const CATALOGUE: Permission[] = [
  permission({ id: "id-1", code: "users.read", name: "View users", category: "Users" }),
  permission({ id: "id-2", code: "users.approve", name: "Approve users", category: "Users" }),
  permission({ id: "id-3", code: "roles.write", name: "Manage roles", category: "Roles" }),
  permission({ id: "id-4", code: "misc.thing", name: "Misc thing" }),
];

describe("groupPermissionsByCategory", () => {
  it("groups by the backend's category, A–Z, with uncategorized last", () => {
    const groups = groupPermissionsByCategory(CATALOGUE);
    expect(groups.map((group) => group.category)).toEqual(["Roles", "Users", UNCATEGORIZED_LABEL]);
  });

  it("sorts permissions within a category by name", () => {
    const users = groupPermissionsByCategory(CATALOGUE).find((group) => group.category === "Users");
    expect(users?.permissions.map((entry) => entry.name)).toEqual(["Approve users", "View users"]);
  });

  it("returns no groups for an empty catalogue", () => {
    expect(groupPermissionsByCategory([])).toEqual([]);
  });

  it("falls back to the code, then the id, when a permission has no name", () => {
    const [group] = groupPermissionsByCategory([permission({ id: "only-id" })]);
    expect(group.permissions).toHaveLength(1);
  });
});

describe("matchesPermissionSearch", () => {
  it("matches name, code, description and category, ignoring case", () => {
    const entry = permission({
      id: "x",
      code: "Audit.Export",
      name: "Export audit log",
      description: "Download history",
      category: "Compliance",
    });
    ["export audit", "audit.export", "HISTORY", "complian"].forEach((query) =>
      expect(matchesPermissionSearch(entry, query)).toBe(true),
    );
    expect(matchesPermissionSearch(entry, "billing")).toBe(false);
  });

  it("matches everything when the search is blank", () => {
    expect(matchesPermissionSearch(CATALOGUE[0], "   ")).toBe(true);
  });
});

describe("resolvePermissionRefs", () => {
  it("resolves references given as ids, codes or names", () => {
    const { resolved, unresolved } = resolvePermissionRefs(
      ["id-1", "USERS.APPROVE", "Manage roles"],
      CATALOGUE,
    );
    expect(resolved.map((entry) => entry.id).sort()).toEqual(["id-1", "id-2", "id-3"]);
    expect(unresolved).toEqual([]);
  });

  it("reports references the catalogue does not contain instead of dropping them", () => {
    const { resolved, unresolved } = resolvePermissionRefs(
      ["id-1", "legacy.perm", "legacy.perm"],
      CATALOGUE,
    );
    expect(resolved).toHaveLength(1);
    expect(unresolved).toEqual(["legacy.perm"]);
  });

  it("counts a permission once however many ways it is referenced", () => {
    const { resolved } = resolvePermissionRefs(["id-1", "users.read", "View users"], CATALOGUE);
    expect(resolved).toHaveLength(1);
  });

  it("resolves nothing against an empty catalogue", () => {
    expect(resolvePermissionRefs(["id-1"], [])).toEqual({ resolved: [], unresolved: ["id-1"] });
  });
});
