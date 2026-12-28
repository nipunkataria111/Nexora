import { describe, expect, it } from "vitest";
import type { CreateWorkflowFormValues } from "../types";
import { validateCreateWorkflowForm, validateWorkflowDetailsForm } from "./workflowFormValidation";

const validValues: CreateWorkflowFormValues = {
  name: "Release Notes Pipeline",
  description: "Draft release notes from merged pull requests.",
  workflowTypeId: "type-sequential",
  phaseId: "phase-1",
};

describe("validateCreateWorkflowForm", () => {
  it("accepts a complete form", () => {
    expect(validateCreateWorkflowForm(validValues, ["PRD to Backlog"])).toEqual({});
  });

  it("requires the phase the workflow belongs to", () => {
    expect(validateCreateWorkflowForm({ ...validValues, phaseId: "" }, [])).toEqual({
      phaseId: "Choose the phase this workflow belongs to.",
    });
  });

  it("requires a name and a description", () => {
    expect(validateCreateWorkflowForm({ ...validValues, name: " ", description: "" }, [])).toEqual({
      name: "Enter a workflow name.",
      description: "Describe what this workflow automates.",
    });
  });

  it("rejects a name another workflow already uses, ignoring case", () => {
    expect(
      validateCreateWorkflowForm({ ...validValues, name: "prd to backlog" }, ["PRD to Backlog"])
        .name,
    ).toBe("A workflow with this name already exists.");
  });
});

describe("validateWorkflowDetailsForm token limit", () => {
  const details = {
    name: "Release Notes",
    description: "Drafts release notes.",
    maxTokens: "100",
    assignedRoleIds: [],
  };

  it("accepts a positive whole number, with spaces around it", () => {
    expect(validateWorkflowDetailsForm({ ...details, maxTokens: " 5000 " }, [], "100")).toEqual({});
  });

  it.each(["", "0", "-1", "2.5", "1e3", "0x10", "5,000", "9007199254740993"])(
    "rejects %j as a new limit",
    (maxTokens) => {
      expect(validateWorkflowDetailsForm({ ...details, maxTokens }, [], "100").maxTokens).toBe(
        "Enter a positive whole number of tokens, without commas.",
      );
    },
  );

  it.each(["", "0", "100"])("leaves an unchanged stored limit of %j alone", (maxTokens) => {
    expect(validateWorkflowDetailsForm({ ...details, maxTokens }, [], maxTokens)).toEqual({});
  });
});
