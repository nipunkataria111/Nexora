import { describe, expect, it } from "vitest";
import type { CreateProjectFormValues } from "../types";
import { validateCreateProjectForm, validateMemberDrafts } from "./projectFormValidation";

const validValues: CreateProjectFormValues = {
  name: "Claims Automation",
  description: "",
  domainId: "domain-healthcare",
  tenantId: "tenant-healthcare",
  projectManagerId: "",
  status: "active",
  phases: [],
};

describe("validateCreateProjectForm", () => {
  it("accepts a complete form", () => {
    expect(validateCreateProjectForm(validValues, ["Healthcare Claims Platform"])).toEqual({});
  });

  it("requires a unique name, a domain and a tenant", () => {
    expect(
      validateCreateProjectForm(
        { ...validValues, name: "healthcare claims platform", domainId: "", tenantId: "" },
        ["Healthcare Claims Platform"],
      ),
    ).toEqual({
      name: "A project with this name already exists.",
      domainId: "Choose a domain.",
      tenantId: "Choose a tenant.",
    });
  });

  it("doesn't require a domain or tenant when none have been set up", () => {
    expect(
      validateCreateProjectForm({ ...validValues, domainId: "", tenantId: "" }, [], {
        hasDomains: false,
        hasTenants: false,
      }),
    ).toEqual({});
  });
});

describe("validateMemberDrafts", () => {
  it("flags invalid and repeated emails, case-insensitively", () => {
    expect(
      validateMemberDrafts([
        { draftKey: "first", email: "sara@example.com", role: "developer" },
        { draftKey: "second", email: "not-an-email", role: "developer" },
        { draftKey: "third", email: "SARA@example.com ", role: "qa_engineer" },
      ]),
    ).toEqual({
      second: "Enter a valid email address.",
      third: "This person is already listed.",
    });
  });
});
