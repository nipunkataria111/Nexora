import { describe, expect, it } from "vitest";
import {
  addActivityEvent,
  classifyEventType,
  decodeEncodedText,
  describeActivityEvent,
  findAgentEntry,
  isSameRun,
  parseActivityEvent,
  readActivityEvent,
  resolveAgentInputs,
  summarizeActivity,
  type ActivityEvent,
} from "./runActivity";

const RUN_ID = "f53fa57e-7396-4dfc-8597-c50abe41e5a3";

/** As received from the stream (shortened output). */
const STEP_COMPLETED = JSON.stringify({
  eventId: `${RUN_ID}:4`,
  eventType: "StepCompleted",
  runId: RUN_ID,
  projectId: "01d105cb-adde-4ae9-a08e-8d345c6a5edc",
  sequence: 4,
  occurredAt: "2026-11-10T11:38:18.3109045+00:00",
  data: {
    stepId: "step-draft-LHX9ba_9wXgvU5xeVW-UO",
    state: JSON.stringify({ output: "# Problem Analysis\n\n## Problem Statement\nStudents…" }),
    agentId: "agent-f2a579dcbb0241e5a88327263ea8b247",
    agentName: "Problem Analyst",
  },
  correlationId: null,
});

let sequence = 0;
function event(eventType: string, data: Record<string, unknown> = {}): ActivityEvent {
  sequence += 1;
  const parsed = parseActivityEvent(
    JSON.stringify({ eventId: `${RUN_ID}:${sequence}`, eventType, runId: RUN_ID, sequence, data }),
  );
  if (!parsed) throw new Error("not an event");
  return parsed;
}

const analyst = { stepId: "step-1", agentId: "agent-1", agentName: "Problem Analyst" };
const writer = { stepId: "step-2", agentId: "agent-2", agentName: "Story Writer" };

describe("parseActivityEvent", () => {
  it("reads a StepCompleted message from the stream, with the agent's output", () => {
    expect(parseActivityEvent(STEP_COMPLETED)).toEqual({
      id: `${RUN_ID}:4`,
      sequence: 4,
      eventType: "StepCompleted",
      kind: "step_completed",
      occurredAt: "2026-11-10T11:38:18.3109045+00:00",
      runId: RUN_ID,
      stepId: "step-draft-LHX9ba_9wXgvU5xeVW-UO",
      agentId: "agent-f2a579dcbb0241e5a88327263ea8b247",
      agentName: "Problem Analyst",
      toolName: "",
      toolCallId: "",
      skillName: "",
      detail: "",
      output: "# Problem Analysis\n\n## Problem Statement\nStudents…",
      input: "",
      state: { output: "# Problem Analysis\n\n## Problem Statement\nStudents…" },
      hasOwnOutput: false,
      toolArguments: "",
      toolResult: "",
      toolCalls: [],
      usage: null,
      durationMs: null,
      model: "",
    });
  });

  it("ignores messages that aren't run events", () => {
    expect(parseActivityEvent("hello")).toBeNull();
    expect(parseActivityEvent(JSON.stringify({ message: "test" }))).toBeNull();
    expect(parseActivityEvent(JSON.stringify({ eventType: "StepCompleted" }))).toBeNull();
  });
});

describe("classifyEventType", () => {
  it.each([
    ["RunStarted", "run_started"],
    ["RunCompleted", "run_completed"],
    ["RunFailed", "run_failed"],
    ["RunCancelled", "run_cancelled"],
    ["RunInterrupted", "run_interrupted"],
    ["ApprovalRequested", "awaiting_approval"],
    ["ApprovalDecided", "approval_decided"],
    ["ApprovalAutoApproved", "approval_decided"],
    ["HumanInputRequested", "awaiting_input"],
    ["HumanInputProvided", "input_provided"],
    ["StepStarted", "step_started"],
    ["AgentInvoked", "step_started"],
    ["StepCompleted", "step_completed"],
    ["StepFailed", "step_failed"],
    ["ToolCalled", "tool_started"],
    ["ToolCallStarted", "tool_started"],
    ["ToolCallCompleted", "tool_completed"],
    ["ToolResult", "tool_completed"],
    ["ToolCallFailed", "tool_failed"],
    ["SkillApplied", "skill_used"],
    ["BudgetUpdated", "other"],
  ])("%s is %s", (eventType, kind) => {
    expect(classifyEventType(eventType)).toBe(kind);
  });
});

describe("summarizeActivity", () => {
  it("gives an agent the workflow uses at several steps an entry per step, in the order they ran", () => {
    const events = [
      event("StepStarted", { ...analyst, stepId: "step-1" }),
      event("StepCompleted", {
        ...analyst,
        stepId: "step-1",
        state: JSON.stringify({ a: "First" }),
      }),
      event("StepStarted", writer),
      event("StepCompleted", { ...writer, state: JSON.stringify({ b: "Draft" }) }),
      event("StepStarted", { ...analyst, stepId: "step-3" }),
      event("ToolCallStarted", { toolName: "rag_search" }),
    ];

    const { agents } = summarizeActivity(events);
    expect(agents.map((agent) => [agent.key, agent.stepId, agent.status])).toEqual([
      ["agent-1", "step-1", "completed"],
      ["agent-2", "step-2", "completed"],
      ["agent-1#2", "step-3", "running"],
    ]);
    expect(agents[2].toolCalls.map((call) => call.toolName)).toEqual(["rag_search"]);
    // A request from that agent belongs to the step it is at now.
    expect(findAgentEntry(agents, "agent-1")?.key).toBe("agent-1#2");
    expect(findAgentEntry(agents, "")?.key).toBe("agent-1#2");
  });

  it("follows each agent with its tool calls, skills and output", () => {
    const events = [
      event("RunStarted"),
      event("StepStarted", analyst),
      event("SkillApplied", { ...analyst, skillName: "Root cause analysis" }),
      event("ToolCallStarted", { toolName: "rag_search" }),
      event("ToolCallCompleted", { toolName: "rag_search" }),
      event("StepCompleted", { ...analyst, state: JSON.stringify({ output: "Analysis" }) }),
      event("StepStarted", writer),
      event("ToolCallStarted", { ...writer, toolName: "jira", toolCallId: "call-1" }),
    ];

    expect(summarizeActivity(events)).toEqual({
      status: "running",
      agents: [
        {
          key: "agent-1",
          agentId: "agent-1",
          agentName: "Problem Analyst",
          stepId: "step-1",
          startSequence: expect.any(Number),
          endSequence: expect.any(Number),
          status: "completed",
          skillsUsed: ["Root cause analysis"],
          toolCalls: [
            {
              key: "rag_search-1",
              toolName: "rag_search",
              status: "completed",
              detail: "",
              arguments: "",
              result: "",
              durationMs: null,
            },
          ],
          input: "",
          output: "Analysis",
          detail: "",
          usage: null,
          durationMs: null,
          model: "",
        },
        {
          key: "agent-2",
          agentId: "agent-2",
          agentName: "Story Writer",
          stepId: "step-2",
          startSequence: expect.any(Number),
          endSequence: null,
          status: "running",
          skillsUsed: [],
          toolCalls: [
            {
              key: "call-1",
              toolName: "jira",
              status: "running",
              detail: "",
              arguments: "",
              result: "",
              durationMs: null,
            },
          ],
          input: "",
          output: "",
          detail: "",
          usage: null,
          durationMs: null,
          model: "",
        },
      ],
      usage: null,
      durationMs: null,
    });
  });

  it("shows a failure with its reason, and nothing as still running once the run is over", () => {
    const events = [
      event("StepStarted", analyst),
      event("ToolCallStarted", { ...analyst, toolName: "rag_search" }),
      event("StepFailed", { ...analyst, error: "Model timed out" }),
      event("RunFailed", { code: "StepFailed" }),
    ];

    const summary = summarizeActivity(events);

    expect(summary.status).toBe("failed");
    expect(summary.agents[0]).toMatchObject({
      status: "failed",
      detail: "Model timed out",
      toolCalls: [{ toolName: "rag_search", status: "failed" }],
    });
  });

  it.each(["ApprovalRequested", "HumanInputRequested"])(
    "keeps the agent that asked at work while the run waits (%s), not failed",
    (requestType) => {
      const events = [
        event("StepStarted", analyst),
        event("ToolCallStarted", { ...analyst, toolName: "rag_search" }),
        event(requestType, { ...analyst, toolName: "web_search" }),
      ];

      const summary = summarizeActivity(events);

      expect(summary.status).not.toBe("running");
      expect(summary.agents[0]).toMatchObject({
        status: "running",
        toolCalls: [{ toolName: "rag_search", status: "running" }],
      });
    },
  );

  it("adds an agent from a completion it never saw start", () => {
    const completed = parseActivityEvent(STEP_COMPLETED);
    if (!completed) throw new Error("not an event");

    expect(summarizeActivity([completed]).agents).toEqual([
      expect.objectContaining({ agentName: "Problem Analyst", status: "completed" }),
    ]);
  });
});

describe("addActivityEvent", () => {
  it("keeps events in sequence order and ignores repeats", () => {
    const first = event("RunStarted");
    const second = event("StepStarted", analyst);

    const events = addActivityEvent(addActivityEvent([], second), first);

    expect(events.map((item) => item.id)).toEqual([first.id, second.id]);
    expect(addActivityEvent(events, second)).toHaveLength(2);
  });
});

describe("describeActivityEvent", () => {
  it("says what happened in a line", () => {
    expect(describeActivityEvent(event("StepStarted", analyst))).toBe("Problem Analyst started");
    expect(
      describeActivityEvent(event("ToolCallStarted", { ...analyst, toolName: "rag_search" })),
    ).toBe("Problem Analyst called rag_search");
    expect(describeActivityEvent(event("StepFailed", { ...analyst, error: "Timed out" }))).toBe(
      "Problem Analyst failed: Timed out",
    );
    expect(describeActivityEvent(event("BudgetUpdated", analyst))).toBe(
      "Budget updated (Problem Analyst)",
    );
  });
});

describe("tool calls listed on an event", () => {
  it("reads a toolCalls array with arguments, result, status and duration", () => {
    const completed = event("StepCompleted", {
      ...analyst,
      toolCalls: [
        {
          id: "call-1",
          name: "rag_search",
          arguments: { query: "internships", document_ids: ["d1"] },
          result: "3 passages found",
          status: "Succeeded",
          durationMs: 1250,
        },
        { function: { name: "jira_create", arguments: "{}" }, error: "Unauthorized" },
      ],
    });

    expect(completed.toolCalls).toEqual([
      {
        id: "call-1",
        name: "rag_search",
        status: "completed",
        arguments: JSON.stringify({ query: "internships", document_ids: ["d1"] }, null, 2),
        result: "3 passages found",
        error: "",
        durationMs: 1250,
      },
      {
        id: "jira_create-2",
        name: "jira_create",
        status: "failed",
        arguments: "{}",
        result: "",
        error: "Unauthorized",
        durationMs: null,
      },
    ]);
    expect(summarizeActivity([completed]).agents[0].toolCalls).toEqual([
      expect.objectContaining({ key: "call-1", toolName: "rag_search", status: "completed" }),
      expect.objectContaining({
        toolName: "jira_create",
        status: "failed",
        detail: "Unauthorized",
      }),
    ]);
  });

  it("reads toolCalls sent as a JSON string or inside the step's state, and keeps them out of the output", () => {
    const asString = event("StepCompleted", {
      ...analyst,
      toolCalls: JSON.stringify([{ toolName: "rag_search", status: "running" }]),
    });
    const inState = event("StepCompleted", {
      ...analyst,
      state: JSON.stringify({
        output: "Done",
        toolCalls: [{ name: "rag_search", result: { hits: 2 } }],
      }),
    });

    expect(asString.toolCalls).toEqual([
      expect.objectContaining({ name: "rag_search", status: "running" }),
    ]);
    expect(inState.toolCalls).toEqual([
      expect.objectContaining({ name: "rag_search", result: JSON.stringify({ hits: 2 }, null, 2) }),
    ]);
    expect(inState.output).toBe("Done");
  });

  it("doesn't show a call twice when its tool events had no id and a list reports it", () => {
    const events = [
      event("ToolCallStarted", { ...analyst, toolName: "rag_search" }),
      event("ToolCallCompleted", { ...analyst, toolName: "rag_search" }),
      event("StepCompleted", {
        ...analyst,
        toolCalls: [{ id: "call-1", name: "rag_search", result: "2 passages", durationMs: 840 }],
      }),
    ];

    expect(summarizeActivity(events).agents[0].toolCalls).toEqual([
      expect.objectContaining({ key: "call-1", result: "2 passages", durationMs: 840 }),
    ]);
  });

  it("completes a tool call that a later list reports finished", () => {
    const events = [
      event("ToolCallStarted", { ...analyst, toolName: "rag_search", toolCallId: "call-9" }),
      event("StepCompleted", {
        ...analyst,
        toolCalls: [{ id: "call-9", name: "rag_search", status: "Completed", result: "ok" }],
      }),
    ];

    expect(summarizeActivity(events).agents[0].toolCalls).toEqual([
      expect.objectContaining({ key: "call-9", status: "completed", result: "ok" }),
    ]);
  });
});

describe("token usage and time taken", () => {
  it.each([
    [{ usage: { inputTokens: 100, outputTokens: 20 } }, 120],
    [
      { usage: JSON.stringify({ prompt_tokens: 100, completion_tokens: 20, total_tokens: 120 }) },
      120,
    ],
    [{ tokenUsage: { promptTokens: 100, completionTokens: 20 } }, 120],
    [{ inputTokens: "100", outputTokens: "20" }, 120],
    [{ state: JSON.stringify({ output: "Done", usage: { totalTokens: 120 } }) }, 120],
  ])("reads tokens from %j", (data, total) => {
    expect(event("StepCompleted", { ...analyst, ...data }).usage?.totalTokens).toBe(total);
  });

  it.each([
    [{ durationMs: 4200 }, 4200],
    [{ elapsedSeconds: 4.2 }, 4200],
    [{ duration: "00:01:02.5000000" }, 62_500],
    [{ duration: "1.00:00:01" }, 86_401_000],
    [{ duration: "PT1M2.5S" }, 62_500],
    [{ usage: { durationMs: 900 } }, 900],
  ])("reads the time taken from %j", (data, durationMs) => {
    expect(event("StepCompleted", { ...analyst, ...data }).durationMs).toBe(durationMs);
  });

  it("keeps usage, model and timings out of the output", () => {
    const completed = event("StepCompleted", {
      ...analyst,
      state: JSON.stringify({ output: "Done", model: "gpt-4o", duration: "00:00:01" }),
    });
    expect(completed.output).toBe("Done");
    expect(completed.model).toBe("gpt-4o");
  });

  it("totals each agent and the run, and times them from their events when none is reported", () => {
    const at = (seconds: number) => `2026-11-10T11:00:${String(seconds).padStart(2, "0")}Z`;
    const timed = (seconds: number, eventType: string, data: Record<string, unknown> = {}) => {
      sequence += 1;
      const parsed = readActivityEvent({
        eventId: `${RUN_ID}:${sequence}`,
        eventType,
        runId: RUN_ID,
        sequence,
        occurredAt: at(seconds),
        data,
      });
      if (!parsed) throw new Error("not an event");
      return parsed;
    };
    const summary = summarizeActivity([
      timed(0, "RunStarted"),
      timed(1, "StepStarted", analyst),
      timed(2, "LlmCallCompleted", { ...analyst, usage: { inputTokens: 50, outputTokens: 10 } }),
      timed(3, "LlmCallCompleted", { ...analyst, usage: { inputTokens: 40, outputTokens: 5 } }),
      timed(6, "StepCompleted", analyst),
      timed(6, "StepStarted", writer),
      timed(9, "StepCompleted", {
        ...writer,
        model: "gpt-4o",
        durationMs: 2500,
        usage: { totalTokens: 300 },
      }),
      timed(10, "RunCompleted"),
    ]);

    expect(
      summary.agents.map(({ usage, durationMs, model }) => ({ usage, durationMs, model })),
    ).toEqual([
      {
        usage: { inputTokens: 90, outputTokens: 15, totalTokens: 105 },
        durationMs: 5000,
        model: "",
      },
      {
        usage: { inputTokens: null, outputTokens: null, totalTokens: 300 },
        durationMs: 2500,
        model: "gpt-4o",
      },
    ]);
    expect(summary.usage).toEqual({ inputTokens: 90, outputTokens: 15, totalTokens: 405 });
    expect(summary.durationMs).toBe(10_000);
  });

  it("names a step that its events identify only by its id after its agent", () => {
    const summary = summarizeActivity([
      event("StepStarted", analyst),
      event("StepCompleted", { stepId: analyst.stepId, state: JSON.stringify({ output: "Done" }) }),
    ]);
    expect(summary.agents).toEqual([
      expect.objectContaining({
        agentName: "Problem Analyst",
        status: "completed",
        output: "Done",
      }),
    ]);
  });
});

describe("agent input", () => {
  it("reads the input a step event reports, or the variables a step started with", () => {
    const fromField = summarizeActivity([
      event("StepStarted", { ...analyst, input: { question: "Who decides?" } }),
    ]);
    const fromState = summarizeActivity([
      event("StepStarted", { ...writer, state: JSON.stringify({ analysis: "Findings" }) }),
    ]);

    expect(fromField.agents[0].input).toBe(JSON.stringify({ question: "Who decides?" }, null, 2));
    expect(fromState.agents[0].input).toBe("Findings");
  });

  it("keeps an input in a completed step's state out of its output", () => {
    const completed = event("StepCompleted", {
      ...analyst,
      state: JSON.stringify({ instruction: "Analyse the PRD", analysis: "Findings" }),
    });
    expect(completed.input).toBe("Analyse the PRD");
    expect(completed.output).toBe("Findings");
  });
});

describe("decodeEncodedText", () => {
  it("reads text the backend JSON-encoded again as the text it holds", () => {
    expect(decodeEncodedText(JSON.stringify("# Q&A\r\n\r\n**Topic:** Backend"))).toBe(
      "# Q&A\r\n\r\n**Topic:** Backend",
    );
    expect(decodeEncodedText(JSON.stringify(JSON.stringify("Twice")))).toBe("Twice");
    expect(decodeEncodedText('"Quoted" on purpose')).toBe('"Quoted" on purpose');
    expect(decodeEncodedText("Plain")).toBe("Plain");
  });

  it("decodes an agent's input and output", () => {
    const completed = event("StepCompleted", {
      ...analyst,
      input: JSON.stringify("Analyse\r\nthe PRD"),
      state: JSON.stringify({ output: JSON.stringify("# Q&A") }),
    });
    expect(completed.input).toBe("Analyse\r\nthe PRD");
    expect(completed.output).toBe("# Q&A");
  });
});

describe("resolveAgentInputs", () => {
  it("gives the first agent the request and each later one only the output of the agent before it", () => {
    const summary = summarizeActivity([
      event("StepStarted", { ...analyst, input: "Instruction with document ids" }),
      event("StepCompleted", { ...analyst, state: JSON.stringify({ analysis: "Analysis" }) }),
      event("StepStarted", { ...writer, input: "Instruction with document ids" }),
      event("StepCompleted", {
        ...writer,
        state: JSON.stringify({ analysis: "Analysis", stories: "Stories" }),
      }),
    ]);

    expect(resolveAgentInputs(summary.agents, "Analyse the PRD")).toEqual([
      "Analyse the PRD",
      "Analysis",
    ]);
  });

  it("shows an input the backend reports as exact instead of inferring one", () => {
    const summary = summarizeActivity([
      event("StepStarted", { ...analyst, input: "Request only", exactInput: "true" }),
      event("StepCompleted", { ...analyst, output: "Analysis" }),
      event("StepStarted", { ...writer, input: "Request and Analysis", exactInput: "true" }),
    ]);

    expect(resolveAgentInputs(summary.agents, "Analyse the PRD")).toEqual([
      "Request only",
      "Request and Analysis",
    ]);
  });

  it("gives agents that ran alongside each other the same input", () => {
    const summary = summarizeActivity([
      event("StepStarted", analyst),
      event("StepStarted", writer),
      event("StepCompleted", { ...analyst, state: JSON.stringify({ output: "Analysis" }) }),
      event("StepCompleted", { ...writer, state: JSON.stringify({ output: "Stories" }) }),
    ]);

    expect(resolveAgentInputs(summary.agents, "Analyse the PRD")).toEqual([
      "Analyse the PRD",
      "Analyse the PRD",
    ]);
  });

  it("uses the input the events report when the request isn't known", () => {
    const summary = summarizeActivity([event("StepStarted", { ...analyst, input: "Reported" })]);
    expect(resolveAgentInputs(summary.agents, "")).toEqual(["Reported"]);
  });
});

describe("an agent's output", () => {
  it("is only what its step wrote, not the variables earlier steps left in the state", () => {
    const summary = summarizeActivity([
      event("StepStarted", { ...analyst, state: JSON.stringify({ request: "Analyse" }) }),
      event("StepCompleted", {
        ...analyst,
        state: JSON.stringify({ request: "Analyse", analysis: "Analysis" }),
      }),
      event("StepStarted", {
        ...writer,
        state: JSON.stringify({ request: "Analyse", analysis: "Analysis" }),
      }),
      event("StepCompleted", {
        ...writer,
        state: JSON.stringify({ request: "Analyse", analysis: "Analysis", stories: "Stories" }),
      }),
    ]);

    expect(summary.agents.map((agent) => agent.output)).toEqual(["Analysis", "Stories"]);
  });

  it("is the step's own output field when it reports one", () => {
    const summary = summarizeActivity([
      event("StepCompleted", {
        ...analyst,
        output: "Own answer",
        state: JSON.stringify({ earlier: "Old", analysis: "Analysis" }),
      }),
    ]);
    expect(summary.agents[0].output).toBe("Own answer");
  });
});

describe("readActivityEvent", () => {
  it("reads a run journal entry as the same event the stream sends", () => {
    const fromJournal = readActivityEvent(
      { sequence: 4, type: "StepCompleted", data: { agentName: "Problem Analyst", state: "{}" } },
      RUN_ID,
    );

    expect(fromJournal).toMatchObject({
      id: `${RUN_ID}:4`,
      kind: "step_completed",
      runId: RUN_ID,
      agentName: "Problem Analyst",
    });
  });
});

describe("isSameRun", () => {
  it("compares run ids regardless of case", () => {
    expect(isSameRun(RUN_ID.toUpperCase(), RUN_ID)).toBe(true);
    expect(isSameRun("run-1", "run-2")).toBe(false);
  });
});
