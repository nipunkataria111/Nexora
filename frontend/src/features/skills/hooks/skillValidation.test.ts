import { describe, expect, it } from "vitest";
import type { SkillSettingsValues } from "../types";
import {
  countSettingsErrors,
  validateCreateSkillForm,
  validateSkillSettings,
} from "./skillValidation";

const validSettings: SkillSettingsValues = {
  name: "Risk Assessment",
  category: "analysis",
  description: "Scores delivery risk.",
};

describe("validateCreateSkillForm", () => {
  it("requires a unique name, a description, and a file when uploading", () => {
    expect(
      validateCreateSkillForm(
        { name: "prd analysis", description: "", creationMethod: "upload" },
        false,
        ["PRD Analysis"],
      ),
    ).toEqual({
      name: "A skill with this name already exists.",
      description: "Describe what this skill does.",
      file: "Choose a file to upload, or create the skill manually.",
    });
    expect(
      validateCreateSkillForm(
        { name: "Risk", description: "Scores risk.", creationMethod: "manual" },
        false,
        [],
      ),
    ).toEqual({});
  });
});

describe("validateSkillSettings", () => {
  it("accepts complete settings", () => {
    expect(validateSkillSettings(validSettings)).toEqual({});
  });

  it("requires a name and a description", () => {
    const settingsErrors = validateSkillSettings({ ...validSettings, name: " ", description: "" });
    expect(settingsErrors).toEqual({
      name: "Enter a skill name.",
      description: "Describe what this skill does.",
    });
    expect(countSettingsErrors(settingsErrors)).toBe(2);
  });
});
