import { describe, expect, it } from "vitest";
import { roleLabelForProject } from "./activeProjectRole";
import type { SessionUser } from "./types";

function user(overrides: Partial<SessionUser>): SessionUser {
  return {
    id: "u1",
    name: "Ann",
    email: "ann@example.com",
    roleLabel: "",
    isAdmin: false,
    assignedProjects: [
      { projectId: "p1", roleNames: ["Product Strategist"] },
      { projectId: "p2", roleNames: ["Reviewer", "Writer"] },
    ],
    ...overrides,
  };
}

describe("roleLabelForProject", () => {
  it("shows the roles held in the selected project", () => {
    expect(roleLabelForProject(user({}), "p1")).toBe("Product Strategist");
    expect(roleLabelForProject(user({}), "p2")).toBe("Reviewer, Writer");
  });

  it("shows nothing for a project the user has no role in", () => {
    expect(roleLabelForProject(user({}), "p3")).toBe("");
    expect(roleLabelForProject(user({}), null)).toBe("");
  });

  it("falls back to the system role for an administrator outside the project's members", () => {
    const admin = user({ isAdmin: true, roleLabel: "Administrator" });
    expect(roleLabelForProject(admin, "p3")).toBe("Administrator");
    expect(roleLabelForProject(admin, "p1")).toBe("Product Strategist");
  });
});
