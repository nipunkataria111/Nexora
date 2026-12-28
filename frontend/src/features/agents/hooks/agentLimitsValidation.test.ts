import { describe, expect, it } from "vitest";
import type { SystemLimits } from "../../systemLimits";
import { validateAgentLimits } from "./agentLimitsValidation";

// Arbitrary numbers made up for these tests: the product ships none.
const LIMITS: SystemLimits = {
  maxOutputTokens: 400,
  maxRunTokens: 5_000,
  maxRunCost: 2.5,
  maxTurns: 6,
  maxToolCalls: 7,
  maxConcurrentRuns: 2,
  maxTemperature: 1.2,
  maxOrchestrationRounds: 8,
  maxLoopIterations: 3,
};

const WITHIN = {
  maxTokens: "400",
  maxRunTokens: "5000",
  maxRunCost: "2.5",
  maxTurns: "6",
  maxToolCalls: "7",
  temperature: "1.2",
};

describe("validateAgentLimits", () => {
  it("accepts values up to the system limits, and blank ones (an active agent needs them at save)", () => {
    expect(validateAgentLimits(WITHIN, LIMITS)).toEqual({});
    expect(
      validateAgentLimits(
        {
          maxTokens: "",
          maxRunTokens: "",
          maxRunCost: "",
          maxTurns: "",
          maxToolCalls: "",
          temperature: "",
        },
        LIMITS,
      ),
    ).toEqual({});
  });

  it("names the system limit when a value goes above it", () => {
    expect(
      validateAgentLimits(
        {
          maxTokens: "401",
          maxRunTokens: "5001",
          maxRunCost: "2.51",
          maxTurns: "7",
          maxToolCalls: "8",
          temperature: "1.3",
        },
        LIMITS,
      ),
    ).toEqual({
      maxTokens: "The system limit is 400.",
      maxRunTokens: "The system limit is 5,000.",
      maxRunCost: "The system limit is 2.5.",
      maxTurns: "The system limit is 6.",
      maxToolCalls: "The system limit is 7.",
      temperature: "The system limit is 1.2.",
    });
  });

  it("checks what a number may be for the limits no other check covers", () => {
    const errors = validateAgentLimits(
      { ...WITHIN, maxRunTokens: "1.5", maxRunCost: "0", maxTurns: "-2", maxToolCalls: "many" },
      LIMITS,
    );
    expect(errors).toEqual({
      maxRunTokens: "Enter a positive whole number.",
      maxRunCost: "Enter a number above 0.",
      maxTurns: "Enter a positive whole number.",
      maxToolCalls: "Enter a positive whole number.",
    });
  });

  it("checks only what it can when the system limits are unknown or one is not set", () => {
    expect(validateAgentLimits({ ...WITHIN, maxTurns: "99999" }, null)).toEqual({});
    expect(
      validateAgentLimits({ ...WITHIN, maxTurns: "99999" }, { ...LIMITS, maxTurns: null }),
    ).toEqual({});
    expect(validateAgentLimits(null, LIMITS)).toEqual({});
  });
});
