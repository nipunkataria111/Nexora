import { describe, expect, it } from "vitest";
import type { AgentFormValues } from "../types";
import { validateAgentForm } from "./agentFormValidation";

const emptyValues: AgentFormValues = {
  name: "",
  description: "",
  llmConfigurationId: "",
  modelName: "",
  skillId: "",
  instructions: "",
  maxTokens: "",
  maxRunTokens: "",
  maxRunCost: "",
  maxTurns: "",
  maxToolCalls: "",
  contextTokens: "",
  temperature: "",
  topP: "",
  toolIds: [],
};

const REQUIRED_LIMIT_ERRORS = {
  maxTokens: "Enter the maximum output tokens.",
  maxRunTokens: "Enter the maximum tokens per run.",
  maxRunCost: "Enter the maximum cost per run.",
  maxTurns: "Enter the maximum model turns per run.",
  maxToolCalls: "Enter the maximum tool calls per run.",
  temperature: "Enter a temperature.",
};

describe("validateAgentForm", () => {
  it("only needs a name for a draft", () => {
    expect(
      validateAgentForm(
        { ...emptyValues, name: "Draft Agent" },
        { saveMode: "draft", existingNames: [] },
      ),
    ).toEqual({});
  });

  it("needs model and skill to create", () => {
    expect(
      validateAgentForm(
        { ...emptyValues, name: "Agent" },
        { saveMode: "create", existingNames: [] },
      ),
    ).toEqual({
      llmConfigurationId: "Choose an LLM configuration.",
      modelName: "Enter the model name.",
      skillId: "Choose a skill.",
      ...REQUIRED_LIMIT_ERRORS,
    });
  });

  it("needs every limit of its own to create, and fills none in", () => {
    const complete: AgentFormValues = {
      ...emptyValues,
      name: "Agent",
      llmConfigurationId: "cfg",
      modelName: "model",
      skillId: "skill",
      maxTokens: "10",
      maxRunTokens: "20",
      maxRunCost: "3",
      maxTurns: "4",
      maxToolCalls: "5",
      temperature: "0.5",
    };
    expect(validateAgentForm(complete, { saveMode: "create", existingNames: [] })).toEqual({});
    Object.keys(REQUIRED_LIMIT_ERRORS).forEach((field) => {
      const errors = validateAgentForm(
        { ...complete, [field]: "  " },
        { saveMode: "create", existingNames: [] },
      );
      expect(Object.keys(errors)).toEqual([field]);
    });
  });

  it("rejects names that differ only by case or surrounding spaces", () => {
    expect(
      validateAgentForm(
        { ...emptyValues, name: "  qa AGENT " },
        { saveMode: "draft", existingNames: ["QA Agent"] },
      ).name,
    ).toBe("An agent with this name already exists.");
  });
});
