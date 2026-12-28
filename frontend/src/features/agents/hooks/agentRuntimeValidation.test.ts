import { describe, expect, it } from "vitest";
import { validateAgentRuntime } from "./agentRuntimeValidation";

const values = { contextTokens: "", maxTokens: "", temperature: "", topP: "" };

describe("validateAgentRuntime", () => {
  it("never lets the budget exceed the discovered capacity", () => {
    expect(validateAgentRuntime({ ...values, contextTokens: "131072" }, 131_072)).toEqual({});
    expect(validateAgentRuntime({ ...values, contextTokens: "64000" }, 131_072)).toEqual({});
    expect(
      validateAgentRuntime({ ...values, contextTokens: "131073" }, 131_072).contextTokens,
    ).toBe("The model's context capacity is 131,072 tokens.");
  });

  it("doesn't bound the budget while the capacity is unknown", () => {
    expect(validateAgentRuntime({ ...values, contextTokens: "999999" }, null)).toEqual({});
  });

  it("rejects malformed values and an output that fills the budget", () => {
    const errors = validateAgentRuntime(
      { contextTokens: "1.5", maxTokens: "0", temperature: "-1", topP: "2" },
      null,
    );
    expect(Object.keys(errors).sort()).toEqual(
      ["contextTokens", "maxTokens", "temperature", "topP"].sort(),
    );
    expect(
      validateAgentRuntime({ ...values, contextTokens: "100", maxTokens: "100" }, null).maxTokens,
    ).toMatch(/below the context budget/);
  });
});
