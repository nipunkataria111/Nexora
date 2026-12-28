import { describe, expect, it } from "vitest";
import { listUnsetLimits, readFormValues, toFormValues } from "./systemLimitsForm";
import type { SystemLimits } from "./types";

// Arbitrary numbers made up for these tests: the product ships none.
const LIMITS: SystemLimits = {
  maxOutputTokens: 300,
  maxRunTokens: 9_000,
  maxRunCost: 4.5,
  maxTurns: 8,
  maxToolCalls: 9,
  maxConcurrentRuns: 3,
  maxTemperature: 0,
  maxOrchestrationRounds: 8,
  maxLoopIterations: 3,
};

const NOTHING_SET: SystemLimits = {
  maxOutputTokens: null,
  maxRunTokens: null,
  maxRunCost: null,
  maxTurns: null,
  maxToolCalls: null,
  maxConcurrentRuns: null,
  maxTemperature: null,
  maxOrchestrationRounds: null,
  maxLoopIterations: null,
};

describe("system limits form", () => {
  it("shows a limit nobody set as a blank field, and a set one as its number", () => {
    expect(toFormValues(NOTHING_SET)).toEqual({
      maxOutputTokens: "",
      maxRunTokens: "",
      maxRunCost: "",
      maxTurns: "",
      maxToolCalls: "",
      maxConcurrentRuns: "",
      maxTemperature: "",
      maxOrchestrationRounds: "",
      maxLoopIterations: "",
    });
    expect(toFormValues(LIMITS).maxRunCost).toBe("4.5");
  });

  it("reads the typed values back, a blank one as not set, and 0 as a valid temperature", () => {
    expect(readFormValues(toFormValues(LIMITS))).toEqual({ limits: LIMITS, errors: {} });
    expect(readFormValues(toFormValues(NOTHING_SET))).toEqual({ limits: NOTHING_SET, errors: {} });
  });

  it("refuses a bad value on its field and returns no limits", () => {
    const typed = {
      ...toFormValues(LIMITS),
      maxOutputTokens: "0",
      maxTurns: "2.5",
      maxRunCost: "-1",
      maxToolCalls: "lots",
      maxTemperature: "-0.1",
    };
    const { limits, errors } = readFormValues(typed);
    expect(limits).toBeNull();
    expect(Object.keys(errors).sort()).toEqual(
      ["maxOutputTokens", "maxRunCost", "maxTemperature", "maxToolCalls", "maxTurns"].sort(),
    );
  });

  it("needs a run to hold at least one full response", () => {
    const { limits, errors } = readFormValues({
      ...toFormValues(LIMITS),
      maxOutputTokens: "9001",
    });
    expect(limits).toBeNull();
    expect(errors.maxRunTokens).toMatch(/at least the output limit/);
  });

  it("lists the limits still unset, which keep runs refused", () => {
    expect(listUnsetLimits(LIMITS)).toEqual([]);
    expect(
      listUnsetLimits({ ...LIMITS, maxTurns: null, maxRunCost: null }).map((field) => field.name),
    ).toEqual(["maxRunCost", "maxTurns"]);
  });
});
