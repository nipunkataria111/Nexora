import { afterEach, describe, expect, it, vi } from "vitest";
import type { HubConnection } from "@microsoft/signalr";
import type { JournalEntry, RunReference } from "../types";
import {
  createSignalRRunEventSource,
  decideApprovalOnHub,
  provideInputOnHub,
  type WorkflowHubEvent,
} from "./signalRRunEventSource";

const run: RunReference = { projectId: "project-1", runId: "run-1" };

function fakeConnection() {
  const handlers = new Map<string, (...args: never[]) => void>();
  const methods: string[] = [];
  const connection = {
    state: "Disconnected",
    on: vi.fn((name: string, callback: (...args: never[]) => void) => handlers.set(name, callback)),
    off: vi.fn((name: string) => handlers.delete(name)),
    onreconnected: vi.fn((callback: () => void) =>
      handlers.set("reconnected", callback as (...args: never[]) => void),
    ),
    start: vi.fn(async () => {
      connection.state = "Connected";
    }),
    stop: vi.fn(async () => {
      connection.state = "Disconnected";
    }),
    invoke: vi.fn(async (method: string) => {
      methods.push(method);
    }),
    fire: (event: WorkflowHubEvent) => handlers.get("WorkflowEvent")?.(event as never),
    reconnect: () => handlers.get("reconnected")?.(),
    methods,
  };
  return connection as unknown as HubConnection & typeof connection;
}

function event(sequence: number, overrides: Partial<WorkflowHubEvent> = {}): WorkflowHubEvent {
  return {
    eventId: `event-${sequence}`,
    eventType: "StepStarted",
    runId: run.runId,
    projectId: run.projectId,
    sequence,
    occurredAt: "2026-01-01T00:00:00Z",
    data: { stepId: `step-${sequence}` },
    ...overrides,
  };
}

function journal(sequence: number): JournalEntry {
  return {
    sequence,
    type: "StepStarted",
    data: { stepId: `step-${sequence}` },
    timestamp: "2026-01-01T00:00:00Z",
  };
}

afterEach(() => vi.restoreAllMocks());

describe("SignalR run event source", () => {
  it("orders events, ignores duplicates and rejects events from other runs", async () => {
    const connection = fakeConnection();
    const controller = new AbortController();
    const events: number[] = [];
    const journalSequences: number[] = [];
    const follow = createSignalRRunEventSource({
      enabled: true,
      connectionFactory: () => connection,
    }).follow(
      run,
      {
        onEvent: (item) => events.push(item.sequence ?? 0),
        onJournal: (entries) => journalSequences.push(...entries.map((entry) => entry.sequence)),
        onNote: () => undefined,
      },
      controller.signal,
      new Promise(() => undefined),
    );
    await vi.waitFor(() =>
      expect(connection.invoke).toHaveBeenCalledWith("SubscribeRun", run.projectId, run.runId),
    );
    connection.fire(event(2));
    connection.fire(event(1));
    connection.fire(event(1));
    connection.fire(event(3, { projectId: "other-project" }));
    expect(events).toEqual([1, 2]);
    expect(journalSequences).toEqual([1, 2]);
    controller.abort();
    await follow;
    expect(connection.invoke).toHaveBeenCalledWith("UnsubscribeRun", run.projectId, run.runId);
  });

  it("resubscribes and merges the journal after reconnect", async () => {
    const connection = fakeConnection();
    const recovered: number[] = [];
    const controller = new AbortController();
    const follow = createSignalRRunEventSource({
      enabled: true,
      connectionFactory: () => connection,
      readJournal: async (_run, after, signal) => {
        expect(signal.aborted).toBe(false);
        recovered.push(after);
        return [journal(after + 1)];
      },
    }).follow(
      run,
      { onEvent: () => undefined, onNote: () => undefined },
      controller.signal,
      new Promise(() => undefined),
    );
    await vi.waitFor(() => expect(connection.methods).toContain("SubscribeRun"));
    connection.reconnect();
    await vi.waitFor(() => expect(recovered).toEqual([0]));
    expect(connection.methods.filter((method) => method === "SubscribeRun")).toHaveLength(2);
    controller.abort();
    await follow;
  });

  it("invokes both HITL hub methods with their typed request payloads", async () => {
    const connection = fakeConnection();
    const controller = new AbortController();
    const follow = createSignalRRunEventSource({
      enabled: true,
      connectionFactory: () => connection,
    }).follow(
      run,
      { onEvent: () => undefined, onNote: () => undefined },
      controller.signal,
      new Promise(() => undefined),
    );
    await vi.waitFor(() => expect(connection.methods).toContain("SubscribeRun"));
    const approval = {
      projectId: run.projectId,
      runId: run.runId,
      approvalId: "approval-1",
      approved: true,
      approveAllForRun: false,
      comment: "ok",
    };
    const input = {
      projectId: run.projectId,
      runId: run.runId,
      inputId: "input-1",
      response: "yes",
      selectedOptions: ["a"],
    };
    await decideApprovalOnHub(approval);
    await provideInputOnHub(input);
    expect(connection.invoke).toHaveBeenCalledWith("DecideApproval", approval);
    expect(connection.invoke).toHaveBeenCalledWith("ProvideInput", input);
    controller.abort();
    await follow;
  });

  it("returns useful errors for an unauthorized subscription and unavailable HITL connection", async () => {
    const connection = fakeConnection();
    connection.invoke.mockRejectedValueOnce(new Error("You do not have access to this run."));
    const note = vi.fn();
    const controller = new AbortController();
    await createSignalRRunEventSource({
      enabled: true,
      connectionFactory: () => connection,
    }).follow(
      run,
      {
        onEvent: () => undefined,
        onNote: (message) => {
          note(message);
          if (message?.includes("You do not have access")) controller.abort();
        },
      },
      controller.signal,
      new Promise(() => undefined),
    );
    expect(note).toHaveBeenCalledWith(expect.stringContaining("You do not have access"));
    await expect(
      decideApprovalOnHub({
        projectId: run.projectId,
        runId: run.runId,
        approvalId: "a",
        approved: false,
        approveAllForRun: false,
        comment: "",
      }),
    ).rejects.toThrow("live run connection is unavailable");
  });
});
