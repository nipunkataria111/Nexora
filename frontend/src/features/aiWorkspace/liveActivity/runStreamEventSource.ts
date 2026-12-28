import { openApiStream } from "../../../api/apiClient";
import { buildApiUrl } from "../../../api/apiConfig";
import { reportError, toAppError, type ErrorCode } from "../../../errors";
import { abortableSleep } from "../../../utils/abortableSleep";
import { fetchRunJournal } from "../api/runsApi";
import type { JournalEntry, RunReference } from "../types";
import {
  classifyEventType,
  isSameRun,
  parseActivityEvent,
  readActivityEvent,
  type ActivityEvent,
} from "./runActivity";
import type { RunEventListener, RunEventSource } from "./runEventSource";

/**
 * The backend gateway's per-run event stream. The gateway checks the signed-in user may see the
 * run, then consumes that run's own queue (`{WorkflowQueue}.{runId without hyphens}`, bound with
 * routing key `{WorkflowRoutingKey}.{runId without hyphens}`) and forwards each message as a
 * Server-Sent Event. The browser never connects to RabbitMQ and never holds its credentials.
 */
export const DEFAULT_RUN_EVENTS_PATH = "/projects/{projectId}/runs/{runId}/events";
export const STREAM_RECONNECT_MS = 1_000;
export const STREAM_MAX_BACKOFF_MS = 15_000;
/** After the run ends, the stream is kept open at most this long for its last events. */
export const STREAM_DRAIN_DEADLINE_MS = 3_000;
const JOURNAL_PAGE_SIZE = 200;

/** Errors no reconnect fixes: the gateway is missing, or this user may not see the run. */
const PERMANENT_ERRORS: readonly ErrorCode[] = [
  "UNAUTHORIZED",
  "FORBIDDEN",
  "NOT_FOUND",
  "VALIDATION_ERROR",
];

/** Events after which a run sends nothing more. */
const FINAL_KINDS = new Set(["run_completed", "run_failed", "run_cancelled"]);

/**
 * The stream's path template, from `VITE_RUN_EVENTS_PATH` (a path under the API base, or a full
 * URL on it). Null when it isn't set: the gateway isn't available, so it is never called.
 */
export function readRunEventsPath(
  configured: string | undefined = import.meta.env.VITE_RUN_EVENTS_PATH,
): string | null {
  const value = (configured ?? "").trim();
  if (!value) return null;
  if (value.toLowerCase() === "default") return DEFAULT_RUN_EVENTS_PATH;
  let path = value;
  if (/^https?:\/\//i.test(value)) {
    try {
      // The template's braces are URL-encoded by the parser; they are put back.
      path = decodeURI(new URL(value).pathname);
    } catch {
      return null;
    }
  }
  if (!path.startsWith("/")) path = `/${path}`;
  const apiBasePath = new URL(buildApiUrl("/")).pathname.replace(/\/$/, "");
  return apiBasePath && path.startsWith(`${apiBasePath}/`) ? path.slice(apiBasePath.length) : path;
}

/** The run's stream path, asking only for events after `afterSequence`. */
export function buildRunEventsPath(
  template: string,
  run: RunReference,
  afterSequence: number,
): string {
  const path = template
    .replaceAll("{projectId}", encodeURIComponent(run.projectId))
    .replaceAll("{runId}", encodeURIComponent(run.runId));
  return `${path}${path.includes("?") ? "&" : "?"}after=${afterSequence}`;
}

/**
 * Reads Server-Sent Events from `stream`, handing each event's data (its `data:` lines joined) to
 * `onData`. Comment lines (`: keep-alive`) and other fields are skipped. Resolves when the stream
 * ends; rejects if reading fails or is aborted.
 */
export async function readServerSentEvents(
  stream: ReadableStream<Uint8Array>,
  onData: (data: string) => void,
): Promise<void> {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let dataLines: string[] = [];
  const dispatchEvent = () => {
    if (dataLines.length > 0) onData(dataLines.join("\n"));
    dataLines = [];
  };
  const readLine = (line: string) => {
    if (line === "") {
      dispatchEvent();
      return;
    }
    if (line.startsWith(":")) return;
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "data") dataLines.push(value);
  };
  try {
    for (;;) {
      const { done, value } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      const lines = buffer.split(/\r\n|\r|\n/);
      // The last piece may be a line still arriving; a finished stream has no more to wait for.
      buffer = done ? "" : (lines.pop() ?? "");
      for (const line of lines) readLine(line);
      if (done) {
        dispatchEvent();
        return;
      }
    }
  } finally {
    reader.releaseLock();
  }
}

export interface RunStreamEventSourceOptions {
  /** Path template with `{projectId}` and `{runId}`, under the API base. */
  eventsPath?: string;
  /** Followed instead when the stream can't be used for this run (no gateway, no access). */
  fallback?: RunEventSource | null;
  openStream?: (path: string, signal: AbortSignal) => Promise<ReadableStream<Uint8Array>>;
  readJournal?: (
    run: RunReference,
    afterSequence: number,
    signal: AbortSignal,
  ) => Promise<JournalEntry[]>;
  reconnectMs?: number;
  maxBackoffMs?: number;
  drainDeadlineMs?: number;
  sleep?: (delayMs: number, signal: AbortSignal) => Promise<void>;
}

/**
 * Follows one run through its own event stream: one connection per followed run, so runs never
 * take each other's events, and several runs can be followed side by side.
 * - Events are applied in `sequence` order; one at or below the last applied sequence is a repeat
 *   and is skipped.
 * - When the connection drops, the run's journal is read from the last applied sequence
 *   (`GET …/journal?after=`) before reconnecting, so nothing sent while disconnected is missed.
 * - It stops (closing the connection, which unsubscribes) when `signal` aborts, when the run's
 *   final event arrives, or shortly after the run has finished. Events it missed by then are
 *   filled in from the journal the run's result is read from, so no further request is made.
 */
export function createRunStreamEventSource({
  eventsPath = DEFAULT_RUN_EVENTS_PATH,
  fallback = null,
  openStream = (path, signal) => openApiStream(path, { signal }),
  readJournal = (run, afterSequence, signal) =>
    fetchRunJournal(run.projectId, run.runId, afterSequence, JOURNAL_PAGE_SIZE, signal),
  reconnectMs = STREAM_RECONNECT_MS,
  maxBackoffMs = STREAM_MAX_BACKOFF_MS,
  drainDeadlineMs = STREAM_DRAIN_DEADLINE_MS,
  sleep = abortableSleep,
}: RunStreamEventSourceOptions = {}): RunEventSource {
  return {
    async follow(
      run: RunReference,
      listener: RunEventListener,
      signal: AbortSignal,
      finished: Promise<void>,
    ): Promise<void> {
      const { onEvent, onNote } = listener;
      // Closed to unsubscribe: when following stops, or once the run has had time to send its last events.
      const connection = new AbortController();
      const unsubscribe = () => connection.abort();
      signal.addEventListener("abort", unsubscribe, { once: true });
      let isFinished = false;
      void finished.then(async () => {
        isFinished = true;
        try {
          await sleep(drainDeadlineMs, connection.signal);
        } catch {
          return;
        }
        connection.abort();
      });

      let lastSequence = 0;
      let eventsApplied = 0;
      let hasEnded = false;
      const apply = (event: ActivityEvent | null) => {
        if (!event || !isSameRun(event.runId, run.runId)) return;
        if (event.sequence !== null) {
          if (event.sequence <= lastSequence) return;
          lastSequence = event.sequence;
        }
        if (FINAL_KINDS.has(classifyEventType(event.eventType))) hasEnded = true;
        if (eventsApplied === 0) onNote(null);
        eventsApplied += 1;
        onEvent(event);
      };

      let hasReportedJournal = false;
      /** Applies the journal's entries after the last applied sequence, in order. */
      const catchUp = async () => {
        try {
          for (;;) {
            const entries = await readJournal(run, lastSequence, connection.signal);
            const before = lastSequence;
            [...entries]
              .sort((left, right) => left.sequence - right.sequence)
              .forEach((entry) => apply(readActivityEvent(entry, run.runId)));
            if (entries.length < JOURNAL_PAGE_SIZE || lastSequence <= before) return;
          }
        } catch (thrownError) {
          if (connection.signal.aborted || hasReportedJournal) return;
          hasReportedJournal = true;
          reportError(toAppError(thrownError), { action: "aiWorkspace/catchUpRunJournal" });
        }
      };

      let failures = 0;
      try {
        onNote("Connecting to this run's live stream…");
        while (!connection.signal.aborted && !hasEnded) {
          // A reconnect first reads what was sent while disconnected.
          if (failures > 0) {
            await catchUp();
            if (hasEnded || connection.signal.aborted) break;
          }
          try {
            const stream = await openStream(
              buildRunEventsPath(eventsPath, run, lastSequence),
              connection.signal,
            );
            if (eventsApplied === 0) onNote("Listening to this run's live stream; no events yet.");
            failures = 0;
            await readServerSentEvents(stream, (data) => apply(parseActivityEvent(data)));
            if (hasEnded || isFinished) break;
            // The gateway ended the stream early: wait, catch up, then reconnect.
            failures = 1;
            try {
              await sleep(reconnectMs, connection.signal);
            } catch {
              break;
            }
          } catch (thrownError) {
            if (connection.signal.aborted) break;
            const error = toAppError(thrownError);
            if (PERMANENT_ERRORS.includes(error.code)) {
              reportError(error, { action: "aiWorkspace/openRunStream" });
              if (!fallback) {
                onNote(`The live stream isn't available for this run: ${error.message}`);
                return;
              }
              onNote(
                "The live stream isn't available for this run, so its journal is shown instead.",
              );
              await fallback.follow(run, listener, signal, finished);
              return;
            }
            // One report per outage, not one per attempt.
            if (failures === 0) reportError(error, { action: "aiWorkspace/followRunStream" });
            failures += 1;
            if (eventsApplied === 0) onNote(`Reconnecting to the live stream: ${error.message}`);
            try {
              await sleep(
                Math.min(reconnectMs * 2 ** (failures - 1), maxBackoffMs),
                connection.signal,
              );
            } catch {
              break;
            }
          }
        }
      } finally {
        signal.removeEventListener("abort", unsubscribe);
        connection.abort();
      }
    },
  };
}
