import { describe, expect, it } from "vitest";
import { describeActivityEvent, readActivityEvent } from "../liveActivity/runActivity";
import { toJournalEntries, type RunSteps } from "./runJournal";

const AT = "2026-12-11T10:00:00Z";

const TEAM: RunSteps = {
  agentsByStep: new Map([["team", { agentId: "", agentName: "" }]]),
  teamSteps: new Set(["team"]),
  agentNames: new Map([
    ["a1", "Triage"],
    ["a2", "Billing"],
  ]),
  terminalSteps: new Set(["end"]),
  lastWorkingStep: "team",
};

function event(seq: number, type: string, data: Record<string, unknown> = {}, agentId?: string) {
  return { seq, type, stepKey: "team", agentId, occurredAt: AT, data };
}

describe("an agent team's journal", () => {
  const entries = toJournalEntries(
    [
      event(1, "step.started", { input: "Refund order 7" }),
      event(2, "agent.turn.started", { agent: "Triage" }, "a1"),
      event(3, "tool.started", { tool: "lookup", callId: "c1" }, "a1"),
      event(4, "orchestration.handoff", { fromAgentId: "a1", toAgentId: "a2" }, "a1"),
      event(5, "agent.turn.completed", { output: "Refund issued." }, "a2"),
      event(6, "orchestration.plan", { kind: "progress_ledger_updated" }),
      event(7, "step.completed", { output: "Refund issued." }),
    ],
    [],
    TEAM,
  );

  it("reports each agent's turn as that agent's work, with its name", () => {
    expect(entries[1]).toMatchObject({
      type: "AgentTurnStarted",
      data: { agentId: "a1", agentName: "Triage" },
    });
    const done = readActivityEvent({ ...entries[4], runId: "r1" });
    expect(done).toMatchObject({ kind: "step_completed", agentId: "a2", output: "Refund issued." });
  });

  it("keeps the agent that called a tool, and says who handed off to whom", () => {
    expect(entries[2].data).toMatchObject({ agentId: "a1", agentName: "Triage" });
    const handoff = readActivityEvent({ ...entries[3], runId: "r1" });
    expect(handoff && describeActivityEvent(handoff)).toContain("Triage handed off to Billing");
    const plan = readActivityEvent({ ...entries[5], runId: "r1" });
    expect(plan && describeActivityEvent(plan)).toContain("progress ledger updated");
  });

  it("does not attribute the team's own start and end to one agent", () => {
    expect(entries[0]).toMatchObject({ type: "TeamStarted", data: { stepId: "team" } });
    expect(entries[6]).toMatchObject({ type: "TeamFinished", data: { stepId: "team" } });
  });
});

describe("an agent team's token usage in the journal", () => {
  const usage = { inputTokens: 900, outputTokens: 100, totalTokens: 1000 };

  it("keeps the team's tokens on its closing event", () => {
    const [done] = toJournalEntries(
      [event(1, "step.completed", { output: "ok", tokenUsage: usage })],
      [],
      TEAM,
    );
    expect(done.type).toBe("TeamFinished");
    expect(JSON.parse(done.data.tokenUsage)).toEqual(usage);
  });

  it("keeps the tokens of a team that failed, as a failure and not as a start", () => {
    const [failed] = toJournalEntries(
      [event(1, "step.failed", { code: "run.x", tokenUsage: usage })],
      [],
      TEAM,
    );
    expect(failed).toMatchObject({ type: "TeamFailed", data: { stepId: "team", code: "run.x" } });
    expect(JSON.parse(failed.data.tokenUsage)).toEqual(usage);
  });

  it("adds no token field when the backend reported none", () => {
    const [done] = toJournalEntries([event(1, "step.completed", { output: "ok" })], [], TEAM);
    expect(done.data).toEqual({ stepId: "team" });
  });
});
