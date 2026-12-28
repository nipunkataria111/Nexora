import { describe, expect, it } from "vitest";
import { AccountNotApprovedError, normalizeSessionUser } from "./authApi";

const identity = { name: "Sam Carter", email: "Sam.Carter@example.com" };

describe("normalizeSessionUser", () => {
  it("maps an approved /auth/status, taking the name from the identity provider", () => {
    expect(
      normalizeSessionUser(
        { status: "Approved", message: "ok", email: "sam.carter@example.com", projects: [] },
        identity,
      ),
    ).toEqual({
      id: "sam.carter@example.com",
      name: "Sam Carter",
      email: "sam.carter@example.com",
      roleLabel: "",
      isAdmin: false,
      assignedProjects: [],
    });
  });

  it("prefers backend displayName and roleLabel when present", () => {
    expect(
      normalizeSessionUser(
        { status: "Approved", email: "a@b.com", displayName: "Ann", roleLabel: "Super Admin" },
        identity,
      ),
    ).toMatchObject({ name: "Ann", roleLabel: "Super Admin" });
  });

  it("rejects accounts that aren't approved with the backend's message", () => {
    expect(() =>
      normalizeSessionUser({ status: "Pending", message: "Awaiting approval." }, identity),
    ).toThrow(new AccountNotApprovedError("Awaiting approval."));
  });
});
