import { describe, expect, it } from "vitest";
import { pickRoleFieldErrors, validateRoleForm } from "./roleValidation";

const VALID = { name: "Auditor", description: "", permissionIds: [] };

describe("validateRoleForm", () => {
  it("accepts a named role, with or without description and permissions", () => {
    expect(validateRoleForm(VALID, [])).toEqual({});
  });

  it("requires a name", () => {
    expect(validateRoleForm({ ...VALID, name: "   " }, [])).toEqual({
      name: "Enter a name for this role.",
    });
  });

  it("rejects a name another role already uses, ignoring case and spacing", () => {
    expect(validateRoleForm({ ...VALID, name: "  auditor " }, [{ name: "Auditor" }])).toEqual({
      name: "A role with this name already exists.",
    });
  });
});

describe("pickRoleFieldErrors", () => {
  it("maps the backend's `permissions` field onto the form's permission selection", () => {
    expect(pickRoleFieldErrors({ name: "Too long", permissions: "Unknown permission" })).toEqual({
      name: "Too long",
      permissionIds: "Unknown permission",
    });
  });

  it("ignores fields the form does not have", () => {
    expect(pickRoleFieldErrors({ somethingElse: "x" })).toEqual({});
    expect(pickRoleFieldErrors(undefined)).toEqual({});
  });
});
