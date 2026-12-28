import { apiRequest } from "../../../api/apiClient";
import { buildApiUrl } from "../../../api/apiConfig";
import { reportError, toAppError } from "../../../errors";
import { abortableSleep } from "../../../utils/abortableSleep";
import { isObject } from "../../../utils/guards";
import { fetchRunJournal } from "../api/runsApi";
import type { JournalEntry, RunReference } from "../types";
import {
  isSameRun,
  parseActivityEvent,
  readActivityEvent,
  type ActivityEvent,
} from "./runActivity";
import type { RunEventListener, RunEventSource } from "./runEventSource";

export const DEFAULT_RECEIVE_PATH = "/rabbitmq-test/receive";
export const RECEIVE_POLL_INTERVAL_MS = 1_000;
export const RECEIVE_MAX_BACKOFF_MS = 15_000;
/** After the run ends, waiting events are read for at most this long before the result is shown. */
export const DRAIN_DEADLINE_MS = 3_000;
const JOURNAL_PAGE_SIZE = 200;

interface ReceiveResponse {
  status: "received" | "empty" | "error";
  /** The message as sent: normally the event's JSON text; an object is accepted too. */
  message: unknown;
  detail: string;
}

function readReceiveResponse(value: unknown): ReceiveResponse | null {
  if (!isObject(value)) return null;
  if (value.status !== "received" && value.status !== "empty" && value.status !== "error") {
    return null;
  }
  return {
    status: value.status,
    message: value.message ?? null,
    detail: typeof value.detail === "string" ? value.detail : "",
  };
}

function readMessageEvent(message: unknown): ActivityEvent | null {
  if (typeof message === "string") return parseActivityEvent(message);
  return readActivityEvent(message);
}

/**
 * The receive endpoint as a path under the API base. `VITE_RABBITMQ_RECEIVE_URL` may be a full URL
 * (as the RabbitMQ test page takes it) or a path.
 */
export function readReceivePath(
  configured: string | undefined = import.meta.env.VITE_RABBITMQ_RECEIVE_URL,
): string {
  const value = (configured ?? "").trim();
  if (!value) return DEFAULT_RECEIVE_PATH;
  let pathname: string;
  try {
    pathname = /^https?:\/\//i.test(value) ? new URL(value).pathname : value.split(/[?#]/, 1)[0];
  } catch {
    return DEFAULT_RECEIVE_PATH;
  }
  const path = pathname.startsWith("/") ? pathname : `/${pathname}`;
  const apiBasePath = new URL(buildApiUrl("/")).pathname.replace(/\/$/, "");
  const relative =
    apiBasePath && path.startsWith(`${apiBasePath}/`) ? path.slice(apiBasePath.length) : path;
  return relative || DEFAULT_RECEIVE_PATH;
}

export interface RabbitMqRunEventSourceOptions {
  receivePath?: string;
  pollIntervalMs?: number;
  maxBackoffMs?: number;
  drainDeadlineMs?: number;
  sleep?: (delayMs: number, signal: AbortSignal) => Promise<void>;
  now?: () => number;
  /** The run's journal after a sequence: what was missed while the stream was unreachable. */
  readJournal?: (
    run: RunReference,
    afterSequence: number,
    signal: AbortSignal,
  ) => Promise<JournalEntry[]>;
}

/**
 * Follows a run through the backend's RabbitMQ receive endpoint, which hands out one message of the
 * shared `nexus.agent-information` queue per request:
 * - polled only while a run is followed; waiting messages are read back to back, and an empty
 *   queue is asked again after `pollIntervalMs`;
 * - only this run's events are reported. Reading a message takes it off the queue, so another
 *   run's events read here are lost to whoever follows that run (a limit of the test endpoint);
 * - once the run has finished, the queue is read until it is empty (or `drainDeadlineMs` passes),
 *   so the last steps' events still arrive;
 * - after the endpoint was unreachable (e.g. a 504), or when the run's events skip a sequence, the
 *   run's journal is read from the last sequence seen (`GET …/journal?after=`) before reading on,
 *   so the panel doesn't show stale progress. Events seen twice carry the same id; the store keeps one.
 */
export function createRabbitMqRunEventSource({
  receivePath = readReceivePath(),
  pollIntervalMs = RECEIVE_POLL_INTERVAL_MS,
  maxBackoffMs = RECEIVE_MAX_BACKOFF_MS,
  drainDeadlineMs = DRAIN_DEADLINE_MS,
  sleep = abortableSleep,
  now = Date.now,
  readJournal = (run, afterSequence, signal) =>
    fetchRunJournal(run.projectId, run.runId, afterSequence, JOURNAL_PAGE_SIZE, signal),
}: RabbitMqRunEventSourceOptions = {}): RunEventSource {
  return {
    async follow(
      run: RunReference,
      { onEvent, onNote }: RunEventListener,
      signal: AbortSignal,
      finished: Promise<void>,
    ): Promise<void> {
      let finishedAt: number | null = null;
      void finished.then(() => {
        finishedAt = now();
      });
      let consecutiveFailures = 0;
      let messagesRead = 0;
      let eventsForRun = 0;
      let lastSequence = 0;
      let needsCatchUp = false;
      let hasReportedJournal = false;

      const report = (event: ActivityEvent) => {
        if (event.sequence !== null) lastSequence = Math.max(lastSequence, event.sequence);
        if (eventsForRun === 0) onNote(null);
        eventsForRun += 1;
        onEvent(event);
      };
      /** Reports the journal's entries after the last sequence seen, in order. */
      const catchUp = async () => {
        needsCatchUp = false;
        try {
          for (;;) {
            const entries = await readJournal(run, lastSequence, signal);
            const before = lastSequence;
            [...entries]
              .sort((left, right) => left.sequence - right.sequence)
              .forEach((entry) => {
                const event = readActivityEvent(entry, run.runId);
                if (event && (event.sequence === null || event.sequence > lastSequence)) {
                  report(event);
                }
              });
            if (entries.length < JOURNAL_PAGE_SIZE || lastSequence <= before) return;
          }
        } catch (thrownError) {
          if (signal.aborted || hasReportedJournal) return;
          hasReportedJournal = true;
          reportError(toAppError(thrownError), { action: "aiWorkspace/catchUpRunJournal" });
        }
      };

      const isDrained = () => finishedAt !== null && now() - finishedAt >= drainDeadlineMs;
      // Says why nothing shows yet, so an empty panel can be told apart from a broken one.
      const noteProgress = () => {
        if (eventsForRun > 0) return;
        onNote(
          messagesRead === 0
            ? "Listening to the live stream; no messages yet."
            : `Read ${messagesRead} ${messagesRead === 1 ? "message" : "messages"} from the live stream, none for this run yet.`,
        );
      };

      noteProgress();
      while (!signal.aborted && !isDrained()) {
        let response: ReceiveResponse | null = null;
        try {
          response = readReceiveResponse(await apiRequest(receivePath, { signal, retries: 0 }));
          if (!response) {
            throw new Error("The live stream endpoint returned an unexpected response.");
          }
          if (response.status === "error") {
            throw new Error(response.detail || "The live stream endpoint couldn't read the queue.");
          }
          consecutiveFailures = 0;
        } catch (thrownError) {
          if (signal.aborted) return;
          const error = toAppError(thrownError);
          // One report per outage, not one per attempt.
          if (consecutiveFailures === 0) {
            reportError(error, { action: "aiWorkspace/followRunActivity" });
          }
          consecutiveFailures += 1;
          needsCatchUp = true;
          if (eventsForRun === 0) {
            const reason = thrownError instanceof Error ? thrownError.message : error.message;
            onNote(`The live stream couldn't be read: ${reason}`);
          }
          // A finished run isn't kept waiting on an endpoint that is failing.
          if (finishedAt !== null) return;
          try {
            await sleep(Math.min(pollIntervalMs * 2 ** consecutiveFailures, maxBackoffMs), signal);
          } catch {
            return;
          }
          continue;
        }

        // Back after an outage: first what the run sent meanwhile.
        if (needsCatchUp) {
          await catchUp();
          if (signal.aborted) return;
        }

        if (response.status === "received" && response.message !== null) {
          messagesRead += 1;
          const event = readMessageEvent(response.message);
          if (event && isSameRun(event.runId, run.runId)) {
            // Events between the last one seen and this one were missed: read them first.
            if (event.sequence !== null && event.sequence > lastSequence + 1) {
              await catchUp();
              if (signal.aborted) return;
            }
            report(event);
          } else {
            noteProgress();
          }
          // More may be waiting: ask again straight away.
          continue;
        }
        // The queue is empty: a finished run has nothing more to report.
        if (finishedAt !== null) return;
        try {
          await sleep(pollIntervalMs, signal);
        } catch {
          return;
        }
      }
    },
  };
}
