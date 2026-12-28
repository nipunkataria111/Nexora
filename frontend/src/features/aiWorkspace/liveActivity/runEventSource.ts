import type { JournalEntry, RunReference } from "../types";
import type { ActivityEvent } from "./runActivity";

export interface RunEventListener {
  onEvent: (event: ActivityEvent) => void;
  /** Durable-shaped copy used by run views that derive step and HITL state from the journal. */
  onJournal?: (entries: readonly JournalEntry[]) => void;
  /**
   * What the source is doing when it has no events to show yet, e.g. "Read 4 messages from the
   * live stream, none for this run yet." Null clears it.
   */
  onNote: (note: string | null) => void;
}

/**
 * Where a run's live activity comes from. The workspace follows a run through this port only, so
 * transport details stay out of the store and UI.
 */
export interface RunEventSource {
  /**
   * Reports the run's events until `signal` aborts, or until `finished` has resolved and nothing
   * more is waiting. Never rejects for a transport failure: live activity is a nice-to-have, the
   * run's outcome is read separately.
   */
  follow(
    run: RunReference,
    listener: RunEventListener,
    signal: AbortSignal,
    finished: Promise<void>,
  ): Promise<void>;
}

let registeredSource: RunEventSource | null = null;

/** Null turns live activity off (the run still executes and reports its outcome). */
export function registerRunEventSource(source: RunEventSource | null): void {
  registeredSource = source;
}

export function getRunEventSource(): RunEventSource | null {
  return registeredSource;
}
