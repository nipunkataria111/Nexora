import { describe, expect, it } from "vitest";
import type { JournalEvent } from "../types";
import { buildRunJournal, parseTokenUsage } from "./buildJournal";

let nextSequence = 1;
function event(type: string, data: Record<string, string> = {}): JournalEvent {
  const sequence = nextSequence;
  nextSequence += 1;
  return {
    sequence,
    type,
    timestamp: new Date(Date.UTC(2026, 10, 1, 9, 0, sequence)).toISOString(),
    data,
  };
}

/** Builds the events (in order) for one test; sequences restart at 1 for each. */
function journalOf(createEvents: () => JournalEvent[]): JournalEvent[] {
  nextSequence = 1;
  return createEvents();
}

function twoStepRun(): JournalEvent[] {
  return journalOf(() => [
    event("RunStarted"),
    event("StepStarted", { stepId: "a", type: "Agent", agentName: "Analyst" }),
    event("StepCompleted", {
      stepId: "a",
      agentName: "Analyst",
      state: JSON.stringify({ analysis: "A" }),
    }),
    event("StepStarted", { stepId: "b", type: "Agent", agentName: "Writer" }),
    event("StepCompleted", {
      stepId: "b",
      agentName: "Writer",
      state: JSON.stringify({ analysis: "A", stories: "S" }),
    }),
    event("RunCompleted"),
  ]);
}

describe("buildRunJournal", () => {
  it("groups events into ordered steps named after their agents", () => {
    const model = buildRunJournal(twoStepRun(), { isRunActive: false });

    expect(model.steps.map((step) => [step.position, step.name, step.stepId, step.status])).toEqual(
      [
        [1, "Analyst", "a", "completed"],
        [2, "Writer", "b", "completed"],
      ],
    );
    expect(model.steps[0].stepType).toBe("Agent");
    expect(model.runEvents.map((runEvent) => runEvent.type)).toEqual([
      "RunStarted",
      "RunCompleted",
    ]);
    expect(model.failure).toBeNull();
  });

  it("derives output from what each step added and input from what was available before it", () => {
    const [analyst, writer] = buildRunJournal(twoStepRun(), { isRunActive: false }).steps;

    expect(analyst.input).toEqual([]);
    expect(analyst.output.map((variable) => variable.key)).toEqual(["analysis"]);
    expect(writer.output.map((variable) => variable.key)).toEqual(["stories"]);
    expect(writer.input).toEqual([
      {
        key: "analysis",
        label: "analysis",
        value: "A",
        producedBy: { position: 1, name: "Analyst" },
      },
    ]);
  });

  it("reads the run's output as what its last step with output returned", () => {
    const { output } = buildRunJournal(twoStepRun(), { isRunActive: false });

    // Step 2 only added `stories`; `analysis` came from step 1 and is not the run's result.
    expect(output.items).toEqual([{ label: "stories", text: "S" }]);
  });

  it("prefers the last step's agent text and skips a final step with no output", () => {
    const events = journalOf(() => [
      event("StepStarted", { stepId: "a", agentName: "Analyst" }),
      event("StepCompleted", {
        stepId: "a",
        agentName: "Analyst",
        output: JSON.stringify("Final answer"),
        state: JSON.stringify({ topic: "T" }),
      }),
      event("StepStarted", { stepId: "end", type: "End" }),
      event("StepCompleted", { stepId: "end", state: JSON.stringify({ topic: "T" }) }),
    ]);
    const { output } = buildRunJournal(events, { isRunActive: false });

    expect(output.items).toEqual([{ label: "Analyst", text: "Final answer" }]);
  });

  it("has no output for a run whose steps wrote nothing", () => {
    const events = journalOf(() => [
      event("StepStarted", { stepId: "a", agentName: "Analyst" }),
      event("StepFailed", { stepId: "a", code: "model.down" }),
    ]);

    expect(buildRunJournal(events, { isRunActive: false }).output).toEqual({
      items: [],
      artifacts: [],
    });
  });

  it("measures a step from its start to its end", () => {
    const [analyst] = buildRunJournal(twoStepRun(), { isRunActive: false }).steps;
    expect(analyst.durationSeconds).toBe(1);
  });

  it("marks a failed step and reports the failure", () => {
    const events = journalOf(() => [
      event("StepStarted", { stepId: "a", agentName: "Analyst" }),
      event("StepFailed", { stepId: "a", code: "model.down", message: "Provider rejected it." }),
      event("RunFailed", { code: "model.down" }),
    ]);
    const model = buildRunJournal(events, { isRunActive: false });

    expect(model.steps[0].status).toBe("failed");
    expect(model.steps[0].error).toEqual({ code: "model.down", message: "Provider rejected it." });
    expect(model.failure).toEqual({
      code: "model.down",
      message: "Provider rejected it.",
      stepName: "Analyst",
    });
  });

  it("does not report a failure for a step that failed and was then retried successfully", () => {
    const events = journalOf(() => [
      event("StepStarted", { stepId: "a" }),
      event("StepFailed", { stepId: "a", code: "flaky" }),
      event("StepStarted", { stepId: "a" }),
      event("StepCompleted", { stepId: "a", state: "{}" }),
      event("RunCompleted"),
    ]);
    expect(buildRunJournal(events, { isRunActive: false }).failure).toBeNull();
  });

  it("shows an unfinished step as running while the run is active, otherwise as not finished", () => {
    const events = journalOf(() => [event("StepStarted", { stepId: "a" })]);
    expect(buildRunJournal(events, { isRunActive: true }).steps[0].status).toBe("running");
    expect(buildRunJournal(events, { isRunActive: false }).steps[0].status).toBe("incomplete");
  });

  it("shows a skipped step when the journal says so", () => {
    const events = journalOf(() => [event("StepSkipped", { stepId: "optional" })]);
    expect(buildRunJournal(events, { isRunActive: false }).steps[0].status).toBe("skipped");
  });

  it("attaches tool calls and files to the step that was open", () => {
    const events = journalOf(() => [
      event("StepStarted", { stepId: "a" }),
      event("ToolCalled", { toolId: "reader" }),
      event("ToolFailed", { toolId: "reader", error: "tool.failed" }),
      event("ToolCalled", { toolId: "writer" }),
      event("ToolCompleted", { toolId: "writer" }),
      event("ArtifactCreated", { artifactId: "x", fileName: "out.csv", contentType: "text/csv" }),
      event("StepCompleted", { stepId: "a", state: "{}" }),
    ]);
    const [step] = buildRunJournal(events, { isRunActive: false }).steps;

    expect(step.toolCalls).toEqual([
      { toolId: "reader", name: "", status: "failed", error: "tool.failed" },
      { toolId: "writer", name: "", status: "completed", error: "" },
    ]);
    expect(step.artifacts).toEqual([{ artifactId: "x", name: "out.csv", contentType: "text/csv" }]);
  });

  it("names tool calls from the event, else from the step's tool list", () => {
    const events = journalOf(() => [
      event("StepStarted", { stepId: "a" }),
      event("ToolCalled", { toolId: "0b99673b", toolName: "rag_search" }),
      event("ToolCompleted", { toolId: "0b99673b" }),
      event("ToolCalled", { toolId: "tool-2" }),
      event("ToolCompleted", { toolId: "tool-2" }),
      event("ToolCalled", { toolId: "tool-3" }),
      event("StepCompleted", {
        stepId: "a",
        state: "{}",
        tools: JSON.stringify([{ Id: "tool-2", Name: "Web search" }]),
      }),
    ]);
    const [step] = buildRunJournal(events, { isRunActive: false }).steps;

    expect(step.toolCalls.map((call) => call.name)).toEqual(["rag_search", "Web search", ""]);
  });

  it("names a step's result variable after the step, not its internal id", () => {
    const events = journalOf(() => [
      event("StepStarted", { stepId: "step-draft-2w4b", agentName: "Market Researcher" }),
      event("StepCompleted", {
        stepId: "step-draft-2w4b",
        state: JSON.stringify({ step_draft_2w4b_result: "Report", topic: "T-shirts" }),
      }),
      event("StepStarted", { stepId: "step-next", agentName: "Reviewer" }),
      event("StepCompleted", {
        stepId: "step-next",
        state: JSON.stringify({ step_draft_2w4b_result: "Report", topic: "T-shirts" }),
      }),
    ]);
    const { steps, output } = buildRunJournal(events, { isRunActive: false });

    expect(steps[0].output.map((variable) => variable.label)).toEqual([
      "Result of Market Researcher",
      "topic",
    ]);
    expect(steps[1].input.map((variable) => variable.label)).toEqual([
      "Result of Market Researcher",
      "topic",
    ]);
    expect(output.items[0].label).toBe("Result of Market Researcher");
  });

  it("keeps a restarted step (after a resume) as a second occurrence", () => {
    const events = journalOf(() => [
      event("StepStarted", { stepId: "a" }),
      event("RunInterrupted", { reason: "host_restart" }),
      event("RunResumed"),
      event("StepStarted", { stepId: "a" }),
      event("StepCompleted", { stepId: "a", state: JSON.stringify({ out: "1" }) }),
    ]);
    const model = buildRunJournal(events, { isRunActive: false });

    expect(model.steps.map((step) => [step.position, step.status])).toEqual([
      [1, "incomplete"],
      [2, "completed"],
    ]);
    expect(model.failure).toBeNull();
  });

  it("names parallel agents together", () => {
    const events = journalOf(() => [
      event("StepStarted", { stepId: "p", agentNames: JSON.stringify(["One", "Two"]) }),
    ]);
    const [step] = buildRunJournal(events, { isRunActive: true }).steps;

    expect(step.name).toBe("One + Two");
    expect(step.agentNames).toEqual(["One", "Two"]);
  });

  it("keeps unreadable state and unknown events instead of failing", () => {
    const events = journalOf(() => [
      event("StepStarted", { stepId: "a" }),
      event("Mystery", { stepId: "a", note: "kept" }),
      event("StepCompleted", { stepId: "a", state: "not json" }),
      event("SomethingElse"),
    ]);
    const model = buildRunJournal(events, { isRunActive: false });

    expect(model.steps[0].status).toBe("completed");
    expect(model.steps[0].output).toEqual([]);
    expect(model.steps[0].events.map((journalEvent) => journalEvent.type)).toEqual([
      "StepStarted",
      "Mystery",
      "StepCompleted",
    ]);
    expect(model.runEvents.map((runEvent) => runEvent.type)).toEqual(["SomethingElse"]);
  });

  it("handles an empty journal", () => {
    expect(buildRunJournal([], { isRunActive: false })).toMatchObject({
      steps: [],
      runEvents: [],
      failure: null,
      eventCount: 0,
    });
  });

  it("reads token usage per step and sums it for the run", () => {
    const usage = (total: number) =>
      JSON.stringify({ inputTokens: total - 10, outputTokens: 10, totalTokens: total });
    const events = journalOf(() => [
      event("StepStarted", { stepId: "a", type: "Agent" }),
      event("StepCompleted", { stepId: "a", state: "{}", tokenUsage: usage(100) }),
      event("StepStarted", { stepId: "b", type: "Agent" }),
      event("StepCompleted", { stepId: "b", state: "{}" }),
      event("StepStarted", { stepId: "c", type: "Agent" }),
      event("StepCompleted", { stepId: "c", state: "{}", tokenUsage: usage(50) }),
    ]);
    const model = buildRunJournal(events, { isRunActive: false });

    expect(model.steps.map((step) => step.tokenUsage?.totalTokens ?? null)).toEqual([
      100,
      null,
      50,
    ]);
    expect(model.tokenUsage).toEqual({ inputTokens: 130, outputTokens: 20, totalTokens: 150 });
  });

  it("counts the tokens an agent team (Magentic, Group Chat, Handoff) reports when it ends", () => {
    const usage = JSON.stringify({ inputTokens: 900, outputTokens: 100, totalTokens: 1000 });
    const events = journalOf(() => [
      event("TeamStarted", { stepId: "team" }),
      event("AgentTurnCompleted", { stepId: "team", output: "done" }),
      event("TeamFinished", { stepId: "team", tokenUsage: usage }),
      event("StepStarted", { stepId: "team", type: "Agent" }),
      event("StepCompleted", { stepId: "team", state: "{}" }),
    ]);
    const model = buildRunJournal(events, { isRunActive: false });
    expect(model.tokenUsage).toEqual({ inputTokens: 900, outputTokens: 100, totalTokens: 1000 });
  });

  it("counts the tokens of a team that failed, and adds team and step usage", () => {
    const usage = (total: number) =>
      JSON.stringify({ inputTokens: total - 10, outputTokens: 10, totalTokens: total });
    const events = journalOf(() => [
      event("StepStarted", { stepId: "a" }),
      event("StepCompleted", { stepId: "a", state: "{}", tokenUsage: usage(100) }),
      event("TeamFailed", { stepId: "team", code: "x", tokenUsage: usage(40) }),
    ]);
    expect(buildRunJournal(events, { isRunActive: false }).tokenUsage?.totalTokens).toBe(140);
  });

  it("reports no total for a team whose calls reported no usage", () => {
    const events = journalOf(() => [event("TeamFinished", { stepId: "team" })]);
    expect(buildRunJournal(events, { isRunActive: false }).tokenUsage).toBeNull();
  });

  it("reports no run total when no step reported usage", () => {
    const events = journalOf(() => [
      event("StepStarted", { stepId: "a" }),
      event("StepCompleted", { stepId: "a", state: "{}" }),
    ]);
    expect(buildRunJournal(events, { isRunActive: false }).tokenUsage).toBeNull();
  });
});

describe("step fields recorded by the backend", () => {
  it("reads agent input and output, tools, skills and the agent's time", () => {
    const events = journalOf(() => [
      event("StepStarted", { stepId: "a", type: "Agent" }),
      event("StepCompleted", {
        stepId: "a",
        state: JSON.stringify({ result: "R" }),
        input: JSON.stringify("the prompt"),
        output: JSON.stringify("R"),
        tools: JSON.stringify([{ Id: "t1", Name: "Search" }, "plain-tool"]),
        skills: JSON.stringify([{ id: "s1", name: "Summarise" }]),
        executionTimeTaken: JSON.stringify({ milliseconds: 1500, seconds: 1.5 }),
      }),
    ]);
    const [step] = buildRunJournal(events, { isRunActive: false }).steps;

    expect(step.agentInput).toEqual(["the prompt"]);
    expect(step.agentOutput).toEqual(["R"]);
    expect(step.tools).toEqual([
      { id: "t1", name: "Search" },
      { id: "plain-tool", name: "plain-tool" },
    ]);
    expect(step.skills).toEqual([{ id: "s1", name: "Summarise" }]);
    expect(step.executionSeconds).toBe(1.5);
    expect(step.otherFields).toEqual([]);
  });

  it("gives one input and output per parallel agent", () => {
    const events = journalOf(() => [
      event("StepStarted", { stepId: "p" }),
      event("StepCompleted", {
        stepId: "p",
        state: "{}",
        input: JSON.stringify(["in one", "in two"]),
        output: JSON.stringify(["out one", "out two"]),
      }),
    ]);
    const [step] = buildRunJournal(events, { isRunActive: false }).steps;
    expect(step.agentInput).toEqual(["in one", "in two"]);
    expect(step.agentOutput).toEqual(["out one", "out two"]);
  });

  it("keeps every field it has no place for, from any event of the step", () => {
    const events = journalOf(() => [
      event("StepStarted", { stepId: "a", type: "Agent", priority: "high" }),
      event("StepCompleted", { stepId: "a", state: "{}", modelVersion: "v2", cost: "0.02" }),
    ]);
    const [step] = buildRunJournal(events, { isRunActive: false }).steps;
    expect(step.otherFields).toEqual([
      { key: "priority", value: "high" },
      { key: "modelVersion", value: "v2" },
      { key: "cost", value: "0.02" },
    ]);
  });

  it("shows nothing for fields the backend did not record", () => {
    const events = journalOf(() => [
      event("StepStarted", { stepId: "a" }),
      event("StepCompleted", { stepId: "a", state: "{}", tools: "oops", executionTimeTaken: "x" }),
    ]);
    const [step] = buildRunJournal(events, { isRunActive: false }).steps;
    expect([step.agentInput, step.agentOutput, step.tools, step.skills]).toEqual([[], [], [], []]);
    expect(step.executionSeconds).toBeNull();
  });
});

describe("parseTokenUsage", () => {
  it("fills a missing total from input and output", () => {
    expect(parseTokenUsage('{"inputTokens":7,"outputTokens":3}')).toEqual({
      inputTokens: 7,
      outputTokens: 3,
      totalTokens: 10,
    });
  });

  it.each([[undefined], [""], ["nope"], ["[]"], ["5"]])("treats %s as not reported", (raw) => {
    expect(parseTokenUsage(raw)).toBeNull();
  });
});

describe("step events that report input, output and tokens separately", () => {
  const usage = JSON.stringify({ inputTokens: 100, outputTokens: 20, totalTokens: 120 });
  const toEvents = (entries: Array<[string, Record<string, string>]>) =>
    entries.map(([type, data], index) => ({
      sequence: index + 1,
      type,
      data: { stepId: "writer", ...data },
      timestamp: "2026-11-27T10:00:00Z",
    }));

  it("keeps them when the run's closing event repeats the step's completion", () => {
    const model = buildRunJournal(
      toEvents([
        ["StepStarted", { input: "Given" }],
        ["StepCompleted", { output: "Answered", tokenUsage: usage }],
        ["StepCompleted", { state: JSON.stringify({ result: "Answered" }) }],
      ]),
      { isRunActive: false },
    );

    expect(model.steps).toHaveLength(1);
    expect(model.steps[0]).toMatchObject({
      status: "completed",
      agentInput: ["Given"],
      agentOutput: ["Answered"],
      tokenUsage: { inputTokens: 100, outputTokens: 20, totalTokens: 120 },
    });
    expect(model.tokenUsage?.totalTokens).toBe(120);
  });

  it("shows a failed step's input and tokens, and clears the failure once it completes", () => {
    const failed = toEvents([
      ["StepStarted", { input: "Given" }],
      ["StepFailed", { code: "llm.timeout", tokenUsage: usage }],
    ]);
    expect(buildRunJournal(failed, { isRunActive: false }).steps[0]).toMatchObject({
      status: "failed",
      agentInput: ["Given"],
      tokenUsage: { totalTokens: 120 },
    });

    const resumed = [
      ...failed,
      {
        ...failed[1],
        sequence: 3,
        type: "StepCompleted",
        data: { stepId: "writer", output: "Ok" },
      },
    ];
    expect(buildRunJournal(resumed, { isRunActive: false }).steps[0]).toMatchObject({
      status: "completed",
      error: null,
      agentOutput: ["Ok"],
    });
  });
});
