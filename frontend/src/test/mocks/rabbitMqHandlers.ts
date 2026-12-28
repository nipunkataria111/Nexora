import { http, HttpResponse } from "msw";
import { API_PREFIX } from "./mockHttp";

/** The mock `nexus.agent-information` queue: each receive request takes the oldest message. */
let queue: string[] = [];

interface MockRunEvent {
  sequence: number;
  eventType: string;
  occurredAt: string;
  data: Record<string, unknown>;
}

/** Every event a run published, which its journal lists too (as the backend's does). */
const eventsByRun = new Map<string, MockRunEvent[]>();

/**
 * Each run's own queue, named as the backend names it: `{WorkflowQueue}.{runId without hyphens}`.
 * The mock gateway (`GET …/runs/{runId}/events`) forwards it as Server-Sent Events.
 */
const runQueues = new Map<string, string[]>();
const WORKFLOW_QUEUE = "nexus.workflow-events";

export function mockRunQueueName(runId: string): string {
  return `${WORKFLOW_QUEUE}.${runId.replaceAll("-", "")}`;
}

export function resetRabbitMqMockQueue(): void {
  queue = [];
  eventsByRun.clear();
  runQueues.clear();
}

/** The run's journal: the same events the stream carried, numbered the same way. */
export function mockRunJournal(runId: string) {
  return (eventsByRun.get(runId) ?? []).map(({ sequence, eventType, occurredAt, data }) => ({
    sequence,
    type: eventType,
    timestamp: occurredAt,
    data,
  }));
}

let sequence = 0;

/** Publishes what a run's agent did, in the backend's event format. */
export function publishMockRunEvents(
  run: { id: string; projectId: string; instruction: string },
  agent: { id: string; name: string },
): void {
  sequence = 0;
  const published: MockRunEvent[] = [];
  eventsByRun.set(run.id, published);
  const event = (eventType: string, data: Record<string, unknown> = {}) => {
    sequence += 1;
    const occurredAt = new Date().toISOString();
    published.push({ sequence, eventType, occurredAt, data });
    return JSON.stringify({
      eventId: `${run.id}:${sequence}`,
      eventType,
      runId: run.id,
      projectId: run.projectId,
      sequence,
      occurredAt,
      data,
      correlationId: null,
    });
  };
  const step = { stepId: "step-analyse", agentId: agent.id, agentName: agent.name };
  const messages = [
    event("RunStarted"),
    event("StepStarted", { ...step, input: run.instruction }),
    event("ToolCallStarted", { ...step, toolName: "rag_search" }),
    event("ToolCallCompleted", { ...step, toolName: "rag_search" }),
    event("StepCompleted", {
      ...step,
      state: JSON.stringify({
        // The run's result too (its journal lists these events), so it stays one plain line.
        output: `Mock API response to: ${run.instruction}`,
      }),
      toolCalls: [
        {
          id: "call-1",
          name: "rag_search",
          arguments: { query: run.instruction },
          result: "2 passages found",
          status: "Succeeded",
          durationMs: 840,
        },
      ],
      model: "gpt-4o",
      usage: { inputTokens: 1250, outputTokens: 310, totalTokens: 1560 },
      duration: "00:00:04.2000000",
    }),
    event("RunCompleted"),
  ];
  queue.push(...messages);
  runQueues.set(mockRunQueueName(run.id), [...messages]);
}

function toServerSentEvents(messages: readonly string[]): string {
  return [": connected", ...messages.map((message) => `data: ${message}`)]
    .map(
      (frame) => `${frame}

`,
    )
    .join("");
}

export const rabbitMqHandlers = [
  // The backend gateway: forwards the run's own queue, from after the sequence the client has.
  http.get(`${API_PREFIX}/projects/:projectId/runs/:runId/events`, ({ params, request }) => {
    const runQueue = runQueues.get(mockRunQueueName(String(params.runId)));
    if (!runQueue) return HttpResponse.json({ title: "Run not found." }, { status: 404 });
    const after = Number(new URL(request.url).searchParams.get("after") ?? 0);
    const messages = runQueue.filter(
      (message) => (JSON.parse(message) as { sequence: number }).sequence > after,
    );
    return new HttpResponse(toServerSentEvents(messages), {
      headers: { "Content-Type": "text/event-stream" },
    });
  }),
  // Same contract as the backend's test endpoint: one message per request, or "empty".
  http.get(`${API_PREFIX}/rabbitmq-test/receive`, () => {
    const message = queue.shift();
    return HttpResponse.json(
      message === undefined
        ? { status: "empty", queue: "nexus.agent-information", message: null }
        : { status: "received", queue: "nexus.agent-information", message },
    );
  }),
];
