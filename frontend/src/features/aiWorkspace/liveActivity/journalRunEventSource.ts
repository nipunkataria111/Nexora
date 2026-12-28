import { reportError, toAppError } from "../../../errors";
import { abortableSleep } from "../../../utils/abortableSleep";
import { fetchRunJournal } from "../api/runsApi";
import type { RunReference } from "../types";
import { readActivityEvent } from "./runActivity";
import type { RunEventListener, RunEventSource } from "./runEventSource";

export const JOURNAL_POLL_INTERVAL_MS = 2_000;
const JOURNAL_PAGE_SIZE = 200;

export interface JournalRunEventSourceOptions {
  pollIntervalMs?: number;
  sleep?: (delayMs: number, signal: AbortSignal) => Promise<void>;
}

/**
 * Follows a run through its journal (`GET …/runs/{runId}/journal?after=`), which records the same
 * events the live stream sends, per run and without taking them from anyone. Only entries after the
 * last one read are requested; once the run has finished it is read one last time.
 */
export function createJournalRunEventSource({
  pollIntervalMs = JOURNAL_POLL_INTERVAL_MS,
  sleep = abortableSleep,
}: JournalRunEventSourceOptions = {}): RunEventSource {
  return {
    async follow(
      run: RunReference,
      { onEvent, onNote }: RunEventListener,
      signal: AbortSignal,
      finished: Promise<void>,
    ): Promise<void> {
      let isFinished = false;
      void finished.then(() => {
        isFinished = true;
      });
      let afterSequence = 0;
      let hasReported = false;

      while (!signal.aborted) {
        // Read after the run has finished, this is the last read.
        const isLastRead = isFinished;
        try {
          for (;;) {
            const entries = await fetchRunJournal(
              run.projectId,
              run.runId,
              afterSequence,
              JOURNAL_PAGE_SIZE,
              signal,
            );
            for (const entry of entries) {
              const event = readActivityEvent(entry, run.runId);
              if (event) onEvent(event);
            }
            const lastSequence = entries.at(-1)?.sequence;
            if (lastSequence === undefined || lastSequence <= afterSequence) break;
            afterSequence = lastSequence;
          }
          if (afterSequence > 0) onNote(null);
        } catch (thrownError) {
          if (signal.aborted) return;
          if (!hasReported) {
            reportError(toAppError(thrownError), { action: "aiWorkspace/followRunJournal" });
            hasReported = true;
          }
        }
        if (isLastRead) return;
        try {
          await Promise.race([sleep(pollIntervalMs, signal), finished]);
        } catch {
          return;
        }
      }
    },
  };
}

export const FALLBACK_AFTER_MS = 5_000;

export interface FallbackRunEventSourceOptions {
  fallbackAfterMs?: number;
  sleep?: (delayMs: number, signal: AbortSignal) => Promise<void>;
}

/**
 * Follows the run through `primary`; if it has reported none of the run's events after
 * `fallbackAfterMs` (or by the time the run finishes), `fallback` is followed as well. Events seen
 * through both carry the same id, so the store keeps one of each.
 */
export function createFallbackRunEventSource(
  primary: RunEventSource,
  fallback: RunEventSource,
  {
    fallbackAfterMs = FALLBACK_AFTER_MS,
    sleep = abortableSleep,
  }: FallbackRunEventSourceOptions = {},
): RunEventSource {
  return {
    async follow(run, listener, signal, finished) {
      let primaryEvents = 0;
      let usingFallback = false;
      const following = primary.follow(
        run,
        {
          onEvent: (event) => {
            primaryEvents += 1;
            listener.onEvent(event);
          },
          // Once the fallback is in use, its state is what the panel shows.
          onNote: (note) => {
            if (!usingFallback) listener.onNote(note);
          },
        },
        signal,
        finished,
      );
      const fallingBack = (async () => {
        try {
          await Promise.race([sleep(fallbackAfterMs, signal), finished]);
        } catch {
          return;
        }
        if (signal.aborted || primaryEvents > 0) return;
        usingFallback = true;
        listener.onNote("No live stream updates for this run, so its journal is shown instead.");
        await fallback.follow(run, listener, signal, finished);
      })();
      await Promise.all([following, fallingBack]);
    },
  };
}
