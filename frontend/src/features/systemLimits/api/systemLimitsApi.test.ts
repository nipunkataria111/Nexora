import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { server } from "../../../test/server";
import { fetchSystemLimits, normalizeSystemLimits, saveSystemLimits } from "./systemLimitsApi";

// Arbitrary numbers made up for these tests: the product ships none.
const SERVER_LIMITS = {
  maxOutputTokens: 300,
  maxRunTokens: 9000,
  maxRunCost: 4.5,
  maxTurns: 8,
  maxToolCalls: 9,
  maxConcurrentRuns: 3,
  maxTemperature: 1.25,
  maxOrchestrationRounds: 8,
  maxLoopIterations: 3,
  updatedAt: "2026-12-02T10:00:00Z",
};

describe("system limits API", () => {
  it("reads every limit, decimals sent as text too, and null as not set", () => {
    expect(
      normalizeSystemLimits({
        ...SERVER_LIMITS,
        maxRunCost: "4.50",
        maxTemperature: null,
        maxLoopIterations: null,
      }),
    ).toEqual({
      maxOutputTokens: 300,
      maxRunTokens: 9000,
      maxRunCost: 4.5,
      maxTurns: 8,
      maxToolCalls: 9,
      maxConcurrentRuns: 3,
      maxTemperature: null,
      maxOrchestrationRounds: 8,
      maxLoopIterations: null,
    });
    expect(() => normalizeSystemLimits("nope")).toThrow(/invalid system limits/);
  });

  it("fetches them from the backend", async () => {
    server.use(http.get("*/system-limits", () => HttpResponse.json(SERVER_LIMITS)));
    expect((await fetchSystemLimits()).maxTurns).toBe(8);
  });

  it("saves all of them with PUT, and reports who is now above a limit", async () => {
    let sentBody: unknown = null;
    server.use(
      http.put("*/system-limits", async ({ request }) => {
        sentBody = await request.json();
        return HttpResponse.json({
          ...SERVER_LIMITS,
          warnings: [
            { limit: "maxOutputTokens", kind: "agents", count: 2 },
            { limit: "notALimit", kind: "agents", count: 5 },
            { limit: "maxConcurrentRuns", kind: "projects", count: 1 },
            { limit: "maxTurns", kind: "agents", count: 0 },
          ],
        });
      }),
    );
    const { updatedAt, ...limits } = SERVER_LIMITS;
    const saved = await saveSystemLimits(normalizeSystemLimits(limits));

    expect(updatedAt).toBeTruthy();
    expect(sentBody).toEqual(limits);
    expect(saved.limits.maxTurns).toBe(8);
    expect(saved.warnings).toEqual([
      { limit: "maxOutputTokens", kind: "agents", count: 2 },
      { limit: "maxConcurrentRuns", kind: "projects", count: 1 },
    ]);
  });

  it("turns a refusal into an error a screen can show", async () => {
    server.use(
      http.put("*/system-limits", () =>
        HttpResponse.json(
          { detail: "this operation requires a system administrator" },
          { status: 403 },
        ),
      ),
    );
    await expect(saveSystemLimits(normalizeSystemLimits(SERVER_LIMITS))).rejects.toMatchObject({
      code: "FORBIDDEN",
    });
  });
});
