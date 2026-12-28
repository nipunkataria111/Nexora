import { describe, expect, it } from "vitest";
import { readActivityEvent, summarizeActivity } from "../liveActivity/runActivity";
import { findRequest, toJournalEntries } from "./runJournal";

const AT = "2026-01-01T10:00:00Z";
const NO_STEPS = {
  agentsByStep: new Map(),
  teamSteps: new Set<string>(),
  agentNames: new Map<string, string>(),
  terminalSteps: new Set<string>(),
  lastWorkingStep: "",
};

/** The questions of one `ask_human` call: same step, agent, tool and time. */
const REQUESTS = ["first", "second", "third"].map((question) => ({
  id: `request-${question}`,
  kind: "input",
  stepKey: "go",
  agentId: "agent",
  tool: "ask_human",
  question,
  requestedAt: AT,
}));

function requested(seq: number, requestId?: string) {
  return {
    seq,
    type: "input.requested",
    stepKey: "go",
    agentId: "agent",
    occurredAt: AT,
    data: { tool: "ask_human", ...(requestId ? { requestId } : {}) },
  };
}

describe("tool calls", () => {
  const call = (seq: number, type: string, data: Record<string, unknown>) => ({
    seq,
    type,
    stepKey: "go",
    agentId: "agent",
    occurredAt: AT,
    data: { tool: "search", toolCallId: "agent:go:1", ...data },
  });
  const steps = (agentId: string) => ({
    ...NO_STEPS,
    agentsByStep: new Map([["go", { agentId, agentName: "Researcher" }]]),
  });

  function summarize(events: ReturnType<typeof call>[], agentId = "agent") {
    const step = { seq: 1, type: "step.started", stepKey: "go", occurredAt: AT, data: {} };
    return summarizeActivity(
      toJournalEntries([step, ...events], [], steps(agentId)).map((entry) =>
        readActivityEvent(entry, "run")!,
      ),
    );
  }

  it("lists a call with its values under the agent of its step", () => {
    const { agents } = summarize([
      call(2, "tool.started", { arguments: { query: "cafes" } }),
      call(3, "tool.completed", { result: "12 found" }),
    ]);

    expect(agents).toHaveLength(1);
    expect(agents[0].toolCalls).toMatchObject([
      { toolName: "search", status: "completed", result: "12 found" },
    ]);
    expect(agents[0].toolCalls[0].arguments).toContain("cafes");
  });

  it("shows why a call failed", () => {
    const { agents } = summarize([
      call(2, "tool.started", {}),
      call(3, "tool.failed", { error: "tool.timeout" }),
    ]);

    expect(agents[0].toolCalls).toMatchObject([{ status: "failed", detail: "tool.timeout" }]);
  });

  it("lists a call repeated after an interrupted attempt once", () => {
    const { agents } = summarize([call(2, "tool.started", {}), call(3, "tool.started", {})]);

    expect(agents[0].toolCalls).toHaveLength(1);
  });

  it("keeps the calls of parallel agents with the step they share", () => {
    const { agents } = summarize(
      [call(2, "tool.started", {}), { ...call(3, "tool.started", {}), agentId: "other" }],
      "",
    );

    expect(agents).toHaveLength(1);
  });
});

describe("questions asked in one call", () => {
  it("matches each event to the question it names, in the order asked", () => {
    const events = REQUESTS.map((request, index) => requested(index + 1, request.id));

    const entries = toJournalEntries(events, REQUESTS, NO_STEPS);

    expect(entries.map((entry) => entry.data.question)).toEqual(["first", "second", "third"]);
    expect(entries.map((entry) => entry.data.inputId)).toEqual(
      REQUESTS.map((request) => request.id),
    );
  });

  it("still finds the question of an event that names none by its time", () => {
    const earlier = { ...REQUESTS[0], requestedAt: "2026-01-01T09:00:00Z" };

    expect(findRequest(requested(1), [REQUESTS[1], earlier], "input")).toBe(REQUESTS[1]);
  });
});
