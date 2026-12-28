import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";
import { server } from "../../../test/server";
import { createFallbackRunEventSource, createJournalRunEventSource } from "./journalRunEventSource";
import { readActivityEvent, type ActivityEvent } from "./runActivity";
import type { RunEventListener, RunEventSource } from "./runEventSource";

const RUN = { projectId: "project-1", runId: "run-1" };
const JOURNAL_URL = "*/projects/project-1/runs/run-1/journal";

function entry(sequence: number, type: string, data: Record<string, string> = {}) {
  return { sequence, type, timestamp: "2026-11-10T11:38:18Z", data };
}

describe("createJournalRunEventSource", () => {
  it("reads only new entries each time, and once more after the run has finished", async () => {
    const pages = [
      [entry(1, "RunStarted"), entry(2, "StepStarted", { agentName: "Problem Analyst" })],
      [],
      [entry(3, "StepCompleted", { agentName: "Problem Analyst", state: '{"output":"Done"}' })],
      [],
    ];
    const afters: string[] = [];
    server.use(
      http.get(JOURNAL_URL, ({ request }) => {
        afters.push(new URL(request.url).searchParams.get("after") ?? "");
        return HttpResponse.json(pages.shift() ?? []);
      }),
    );
    let finish = () => undefined as void;
    const finished = new Promise<void>((resolve) => {
      finish = resolve;
    });
    const events: ActivityEvent[] = [];

    await createJournalRunEventSource({
      sleep: () => {
        finish();
        return Promise.resolve();
      },
    }).follow(
      RUN,
      { onEvent: (event) => events.push(event), onNote: () => undefined },
      new AbortController().signal,
      finished,
    );

    expect(events.map((event) => event.id)).toEqual(["run-1:1", "run-1:2", "run-1:3"]);
    expect(events[2].output).toBe("Done");
    expect(afters).toEqual(["0", "2", "2", "3"]);
  });
});

describe("createFallbackRunEventSource", () => {
  const event = (sequence: number) =>
    readActivityEvent({ eventType: "StepStarted", runId: "run-1", sequence }) as ActivityEvent;

  function fakeSource(events: ActivityEvent[]): RunEventSource & { followed: number } {
    const source = {
      followed: 0,
      follow: async (
        _run: unknown,
        { onEvent }: RunEventListener,
        _signal: AbortSignal,
        finished: Promise<void>,
      ) => {
        source.followed += 1;
        events.forEach(onEvent);
        await finished;
      },
    };
    return source;
  }

  it("leaves the fallback alone when the stream delivers the run's events", async () => {
    const primary = fakeSource([event(1)]);
    const fallback = fakeSource([event(2)]);
    const received: ActivityEvent[] = [];

    await createFallbackRunEventSource(primary, fallback, {
      sleep: () => Promise.resolve(),
    }).follow(
      RUN,
      { onEvent: (item) => received.push(item), onNote: () => undefined },
      new AbortController().signal,
      Promise.resolve(),
    );

    expect(fallback.followed).toBe(0);
    expect(received.map((item) => item.id)).toEqual(["run-1:1"]);
  });

  it("follows the journal when the stream has nothing for the run, and says so", async () => {
    const primary = fakeSource([]);
    const fallback = fakeSource([event(1), event(2)]);
    const received: ActivityEvent[] = [];
    const onNote = vi.fn();

    await createFallbackRunEventSource(primary, fallback, {
      sleep: () => Promise.resolve(),
    }).follow(
      RUN,
      { onEvent: (item) => received.push(item), onNote },
      new AbortController().signal,
      Promise.resolve(),
    );

    expect(fallback.followed).toBe(1);
    expect(received.map((item) => item.id)).toEqual(["run-1:1", "run-1:2"]);
    expect(onNote).toHaveBeenCalledWith(
      "No live stream updates for this run, so its journal is shown instead.",
    );
  });
});
