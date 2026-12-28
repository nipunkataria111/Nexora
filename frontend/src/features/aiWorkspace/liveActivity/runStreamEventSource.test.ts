import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";
import { setAccessTokenProvider } from "../../../api/apiClient";
import { publishMockRunEvents, mockRunQueueName } from "../../../test/mocks/rabbitMqHandlers";
import { server } from "../../../test/server";
import type { JournalEntry } from "../types";
import type { ActivityEvent } from "./runActivity";
import type { RunEventSource } from "./runEventSource";
import {
  DEFAULT_RUN_EVENTS_PATH,
  buildRunEventsPath,
  createRunStreamEventSource,
  readRunEventsPath,
  readServerSentEvents,
} from "./runStreamEventSource";

const RUN = { projectId: "project-1", runId: "8e4d8c69-5954-c26c-eb2c-5a412c3e2ae3" };
const encoder = new TextEncoder();

function message(sequence: number, eventType = "StepStarted", runId = RUN.runId): string {
  return JSON.stringify({ eventId: `${runId}:${sequence}`, eventType, runId, sequence, data: {} });
}

function frames(...messages: string[]): string {
  return messages.map((text) => `data: ${text}\n\n`).join("");
}

/** A stream of `chunks`; then it ends, fails with `error`, or stays open until `signal` aborts. */
function streamOf(
  chunks: string[],
  end: { error?: Error; signal?: AbortSignal } = {},
): ReadableStream<Uint8Array> {
  const waiting = [...chunks];
  return new ReadableStream({
    start(controller) {
      end.signal?.addEventListener("abort", () =>
        controller.error(new DOMException("Aborted", "AbortError")),
      );
    },
    // One chunk per read, so every chunk is read before the stream ends or fails.
    pull(controller) {
      const chunk = waiting.shift();
      if (chunk !== undefined) controller.enqueue(encoder.encode(chunk));
      else if (end.error) controller.error(end.error);
      else if (!end.signal) controller.close();
    },
  });
}

function journalEntry(sequence: number, type = "StepStarted"): JournalEntry {
  return { sequence, type, data: {} };
}

const never = new Promise<void>(() => undefined);
const noSleep = () => Promise.resolve();

function collect() {
  const events: ActivityEvent[] = [];
  const notes: (string | null)[] = [];
  return {
    events,
    notes,
    listener: {
      onEvent: (event: ActivityEvent) => events.push(event),
      onNote: (note: string | null) => notes.push(note),
    },
  };
}

describe("readServerSentEvents", () => {
  it("joins data lines, skips comments and reads frames split across chunks", async () => {
    const received: string[] = [];
    await readServerSentEvents(
      streamOf([": keep-alive\r\n\r\nda", "ta: one\r\ndata: two\r\n\r\nid: 3\ndata:", "three\n"]),
      (data) => received.push(data),
    );

    expect(received).toEqual(["one\ntwo", "three"]);
  });
});

describe("readRunEventsPath", () => {
  it("is off until configured, and takes a path or a full URL under the API base", () => {
    expect(readRunEventsPath("")).toBeNull();
    expect(readRunEventsPath(undefined)).toBeNull();
    expect(readRunEventsPath("default")).toBe(DEFAULT_RUN_EVENTS_PATH);
    expect(readRunEventsPath("projects/{projectId}/runs/{runId}/stream")).toBe(
      "/projects/{projectId}/runs/{runId}/stream",
    );
    expect(
      readRunEventsPath("https://api.example.com/api/projects/{projectId}/runs/{runId}/events"),
    ).toBe(DEFAULT_RUN_EVENTS_PATH);
  });

  it("asks for the run's own stream, after the last sequence held", () => {
    expect(buildRunEventsPath(DEFAULT_RUN_EVENTS_PATH, RUN, 7)).toBe(
      `/projects/project-1/runs/${RUN.runId}/events?after=7`,
    );
  });
});

describe("createRunStreamEventSource", () => {
  afterEach(() => setAccessTokenProvider(null));

  it("follows the run's own queue through the gateway, signed in, until the run's final event", async () => {
    publishMockRunEvents(
      { id: RUN.runId, projectId: RUN.projectId, instruction: "Analyse the PRD" },
      { id: "agent-1", name: "PRD Analyst" },
    );
    setAccessTokenProvider(() => Promise.resolve("user-token"));
    const requests: { url: string; authorization: string | null }[] = [];
    server.events.on("request:start", ({ request }) => {
      requests.push({ url: request.url, authorization: request.headers.get("Authorization") });
    });
    const { events, listener } = collect();

    await createRunStreamEventSource().follow(RUN, listener, new AbortController().signal, never);
    server.events.removeAllListeners();

    expect(mockRunQueueName(RUN.runId)).toBe(
      "nexus.workflow-events.8e4d8c695954c26ceb2c5a412c3e2ae3",
    );
    expect(events.map((event) => event.eventType)).toEqual([
      "RunStarted",
      "StepStarted",
      "ToolCallStarted",
      "ToolCallCompleted",
      "StepCompleted",
      "RunCompleted",
    ]);
    // One request, to the run's stream: no journal reads while the stream works.
    expect(requests).toEqual([
      {
        url: expect.stringContaining(`/projects/project-1/runs/${RUN.runId}/events?after=0`),
        authorization: "Bearer user-token",
      },
    ]);
  });

  it("catches up from the journal after a dropped connection, then resumes after the last sequence", async () => {
    const paths: string[] = [];
    const openStream = vi.fn((path: string) => {
      paths.push(path);
      return Promise.resolve(
        paths.length === 1
          ? streamOf([frames(message(1, "RunStarted"), message(2))], {
              error: new TypeError("network"),
            })
          : streamOf([frames(message(4), message(5, "RunCompleted"))]),
      );
    });
    const readJournal = vi.fn(() =>
      Promise.resolve([journalEntry(3), journalEntry(2), journalEntry(4)]),
    );
    const { events, listener } = collect();

    await createRunStreamEventSource({ openStream, readJournal, sleep: noSleep }).follow(
      RUN,
      listener,
      new AbortController().signal,
      never,
    );

    expect(readJournal).toHaveBeenCalledWith(RUN, 2, expect.any(AbortSignal));
    expect(paths.map((path) => path.split("?")[1])).toEqual(["after=0", "after=4"]);
    // In sequence order, each once: the journal's repeat of 2 and the stream's repeat of 4 are skipped.
    expect(events.map((event) => event.sequence)).toEqual([1, 2, 3, 4, 5]);
  });

  it("keeps only this run's events", async () => {
    const { events, listener } = collect();

    await createRunStreamEventSource({
      openStream: () =>
        Promise.resolve(
          streamOf([frames(message(1, "StepStarted", "another-run"), message(1, "RunCompleted"))]),
        ),
    }).follow(RUN, listener, new AbortController().signal, never);

    expect(events.map((event) => event.runId)).toEqual([RUN.runId]);
  });

  it("closes the connection when following stops", async () => {
    let connection: AbortSignal | null = null;
    const following = new AbortController();
    const { events, listener } = collect();

    const done = createRunStreamEventSource({
      openStream: (_path, signal) => {
        connection = signal;
        return Promise.resolve(streamOf([frames(message(1))], { signal }));
      },
      readJournal: () => Promise.reject(new Error("must not be read")),
    }).follow(
      RUN,
      {
        ...listener,
        onEvent: (event) => {
          listener.onEvent(event);
          following.abort();
        },
      },
      following.signal,
      never,
    );

    await expect(done).resolves.toBeUndefined();
    expect((connection as AbortSignal | null)?.aborted).toBe(true);
    expect(events.map((event) => event.sequence)).toEqual([1]);
  });

  it("stops shortly after the run has finished, without reading the journal again", async () => {
    let finish = () => undefined as void;
    const finished = new Promise<void>((resolve) => {
      finish = resolve;
    });
    const readJournal = vi.fn(() => Promise.resolve([]));

    await createRunStreamEventSource({
      openStream: (_path, signal) => {
        finish();
        return Promise.resolve(streamOf([], { signal }));
      },
      readJournal,
      sleep: noSleep,
    }).follow(RUN, collect().listener, new AbortController().signal, finished);

    expect(readJournal).not.toHaveBeenCalled();
  });

  it("follows the fallback when the gateway refuses the run", async () => {
    server.use(
      http.get("*/projects/project-1/runs/:runId/events", () =>
        HttpResponse.json({ title: "You can't see this run." }, { status: 403 }),
      ),
    );
    const fallback: RunEventSource = { follow: vi.fn(() => Promise.resolve()) };
    const { notes, listener } = collect();

    await createRunStreamEventSource({ fallback }).follow(
      RUN,
      listener,
      new AbortController().signal,
      never,
    );

    expect(fallback.follow).toHaveBeenCalledOnce();
    expect(notes.at(-1)).toBe(
      "The live stream isn't available for this run, so its journal is shown instead.",
    );
  });

  it("follows several runs side by side, each on its own stream", async () => {
    const other = { projectId: RUN.projectId, runId: "11111111-2222-3333-4444-555555555555" };
    publishMockRunEvents(
      { id: RUN.runId, projectId: RUN.projectId, instruction: "first" },
      { id: "agent-1", name: "First" },
    );
    publishMockRunEvents(
      { id: other.runId, projectId: other.projectId, instruction: "second" },
      { id: "agent-2", name: "Second" },
    );
    const source = createRunStreamEventSource();
    const first = collect();
    const second = collect();

    await Promise.all([
      source.follow(RUN, first.listener, new AbortController().signal, never),
      source.follow(other, second.listener, new AbortController().signal, never),
    ]);

    expect(first.events).toHaveLength(6);
    expect(second.events).toHaveLength(6);
    expect(first.events.every((event) => event.runId === RUN.runId)).toBe(true);
    expect(second.events.every((event) => event.runId === other.runId)).toBe(true);
  });
});
