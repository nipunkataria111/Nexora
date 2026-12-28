import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";
import { server } from "../../../test/server";
import {
  createRabbitMqRunEventSource,
  DEFAULT_RECEIVE_PATH,
  readReceivePath,
} from "./rabbitMqRunEventSource";
import type { ActivityEvent } from "./runActivity";

const RUN = { projectId: "project-1", runId: "run-1" };
const IGNORE = { onEvent: () => undefined, onNote: () => undefined };

function message(runId: string, sequence: number, eventType = "StepStarted") {
  return JSON.stringify({ eventId: `${runId}:${sequence}`, eventType, runId, sequence, data: {} });
}

/** Serves the given receive responses in order, then "empty"; counts the requests. */
function serveQueue(responses: unknown[]) {
  const requests = { count: 0 };
  server.use(
    http.get("*/rabbitmq-test/receive", () => {
      requests.count += 1;
      return HttpResponse.json(responses.shift() ?? { status: "empty", message: null });
    }),
  );
  return requests;
}

const received = (text: string) => ({ status: "received", message: text });

describe("createRabbitMqRunEventSource", () => {
  it("reports only this run's events, reading waiting messages back to back", async () => {
    serveQueue([
      received(message("run-1", 1, "RunStarted")),
      received(message("other-run", 1)),
      received("not json"),
      received(message("run-1", 2)),
    ]);
    const sleep = vi.fn(() => Promise.resolve());
    const events: ActivityEvent[] = [];

    await createRabbitMqRunEventSource({ sleep }).follow(
      RUN,
      { onEvent: (event) => events.push(event), onNote: () => undefined },
      new AbortController().signal,
      Promise.resolve(),
    );

    expect(events.map((event) => event.id)).toEqual(["run-1:1", "run-1:2"]);
    // No pause between waiting messages; it stopped at the first empty reply of a finished run.
    expect(sleep).not.toHaveBeenCalled();
  });

  it("waits between polls while the queue is empty and the run is still going", async () => {
    let finish = () => undefined as void;
    const finished = new Promise<void>((resolve) => {
      finish = resolve;
    });
    const requests = serveQueue([
      { status: "empty", message: null },
      received(message("run-1", 1)),
    ]);
    const sleep = vi.fn(() => {
      finish();
      return Promise.resolve();
    });
    const events: ActivityEvent[] = [];

    await createRabbitMqRunEventSource({ sleep, pollIntervalMs: 500 }).follow(
      RUN,
      { onEvent: (event) => events.push(event), onNote: () => undefined },
      new AbortController().signal,
      finished,
    );

    expect(sleep).toHaveBeenCalledWith(500, expect.any(AbortSignal));
    expect(events.map((event) => event.id)).toEqual(["run-1:1"]);
    expect(requests.count).toBe(3);
  });

  it("stops when the request is cancelled", async () => {
    serveQueue([]);
    const controller = new AbortController();
    const sleep = vi.fn((_delay: number, signal: AbortSignal) => {
      controller.abort();
      return Promise.reject(signal.reason);
    });

    await expect(
      createRabbitMqRunEventSource({ sleep }).follow(
        RUN,
        IGNORE,
        controller.signal,
        new Promise(() => undefined),
      ),
    ).resolves.toBeUndefined();
  });

  it("gives up on a failing endpoint once the run is over, without failing", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    server.use(http.get("*/rabbitmq-test/receive", () => HttpResponse.json({ status: "error" })));

    await expect(
      createRabbitMqRunEventSource().follow(
        RUN,
        IGNORE,
        new AbortController().signal,
        Promise.resolve(),
      ),
    ).resolves.toBeUndefined();
  });

  it("stops reading a busy queue a while after the run is over", async () => {
    server.use(
      http.get("*/rabbitmq-test/receive", () =>
        HttpResponse.json(received(message("other-run", 1))),
      ),
    );
    let time = 0;

    await createRabbitMqRunEventSource({ drainDeadlineMs: 100, now: () => (time += 30) }).follow(
      RUN,
      IGNORE,
      new AbortController().signal,
      Promise.resolve(),
    );

    expect(time).toBeGreaterThanOrEqual(100);
  });
});

describe("catching up from the run's journal", () => {
  const journalEntry = (sequence: number) => ({
    sequence,
    type: "StepStarted",
    data: { runId: "run-1", eventId: `run-1:${sequence}` },
  });

  it("reads what was missed during an outage from the last sequence seen", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    serveQueue([
      received(message("run-1", 1)),
      { status: "error", detail: "Gateway timeout" },
      received(message("run-1", 4)),
    ]);
    const readJournal = vi.fn(() => Promise.resolve([journalEntry(2), journalEntry(3)]));
    const events: ActivityEvent[] = [];
    let finish = () => undefined as void;
    const finished = new Promise<void>((resolve) => {
      finish = resolve;
    });

    await createRabbitMqRunEventSource({
      // The run ends once the stream has had its last event.
      sleep: () => {
        if (events.length === 4) finish();
        return Promise.resolve();
      },
      readJournal,
    }).follow(
      RUN,
      { onEvent: (event) => events.push(event), onNote: () => undefined },
      new AbortController().signal,
      finished,
    );

    expect(readJournal).toHaveBeenCalledTimes(1);
    expect(readJournal).toHaveBeenCalledWith(RUN, 1, expect.any(AbortSignal));
    expect(events.map((event) => event.sequence)).toEqual([1, 2, 3, 4]);
  });

  it("reads skipped sequences before reporting a later event, and nothing when none are skipped", async () => {
    serveQueue([received(message("run-1", 1)), received(message("run-1", 3))]);
    const readJournal = vi.fn(() => Promise.resolve([journalEntry(2)]));
    const events: ActivityEvent[] = [];

    await createRabbitMqRunEventSource({ sleep: () => Promise.resolve(), readJournal }).follow(
      RUN,
      { onEvent: (event) => events.push(event), onNote: () => undefined },
      new AbortController().signal,
      Promise.resolve(),
    );

    expect(readJournal).toHaveBeenCalledTimes(1);
    expect(readJournal).toHaveBeenCalledWith(RUN, 1, expect.any(AbortSignal));
    expect(events.map((event) => event.sequence)).toEqual([1, 2, 3]);
  });
});

describe("readReceivePath", () => {
  it("uses the configured URL's path under the API, or the default", () => {
    expect(readReceivePath("")).toBe(DEFAULT_RECEIVE_PATH);
    expect(readReceivePath("/custom/receive")).toBe("/custom/receive");
    expect(readReceivePath("http://localhost:3000/api/rabbitmq-test/receive")).toBe(
      "/rabbitmq-test/receive",
    );
  });
});

describe("what the stream reports while it has nothing for the run", () => {
  it("says how many messages it read for other runs, then clears once the run's events arrive", async () => {
    serveQueue([
      received(message("other-run", 1)),
      received(message("other-run", 2)),
      received(message("RUN-1", 1)),
    ]);
    const notes: Array<string | null> = [];
    const events: ActivityEvent[] = [];

    await createRabbitMqRunEventSource({ sleep: () => Promise.resolve() }).follow(
      RUN,
      { onEvent: (event) => events.push(event), onNote: (note) => notes.push(note) },
      new AbortController().signal,
      Promise.resolve(),
    );

    expect(notes).toEqual([
      "Listening to the live stream; no messages yet.",
      "Read 1 message from the live stream, none for this run yet.",
      "Read 2 messages from the live stream, none for this run yet.",
      null,
    ]);
    // Run ids are compared regardless of case.
    expect(events.map((event) => event.id)).toEqual(["RUN-1:1"]);
  });

  it("says why the stream can't be read", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    server.use(
      http.get("*/rabbitmq-test/receive", () =>
        HttpResponse.json({ status: "error", detail: "Queue not found" }),
      ),
    );
    const notes: Array<string | null> = [];

    await createRabbitMqRunEventSource().follow(
      RUN,
      { onEvent: () => undefined, onNote: (note) => notes.push(note) },
      new AbortController().signal,
      Promise.resolve(),
    );

    expect(notes.at(-1)).toBe("The live stream couldn't be read: Queue not found");
  });

  it("accepts a message the endpoint sends as an object", async () => {
    serveQueue([
      { status: "received", message: { eventType: "StepStarted", runId: "run-1", sequence: 1 } },
    ]);
    const events: ActivityEvent[] = [];

    await createRabbitMqRunEventSource({ sleep: () => Promise.resolve() }).follow(
      RUN,
      { onEvent: (event) => events.push(event), onNote: () => undefined },
      new AbortController().signal,
      Promise.resolve(),
    );

    expect(events.map((event) => event.id)).toEqual(["run-1:1"]);
  });
});
