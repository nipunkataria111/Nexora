import { useEffect, useState } from "react";
import { fetchRunSummary } from "../api/runsApi";

/**
 * What the thread shows for a run's summary. `loading` and `none` show nothing (the run has no summary to wait for);
 * `pending` is a summary being written; `ready` has its text; `unavailable` could not be written or read.
 */
export type RunSummaryView =
  | { status: "loading" | "pending" | "unavailable" | "none"; text: null }
  | { status: "ready"; text: string };

const FAST_POLL_MS = 2_000;
const SLOW_POLL_MS = 5_000;
const FAST_POLL_FOR_MS = 30_000;
/** A summary still not written after this long is shown as unavailable (the backend gives up on it too). */
const GIVE_UP_AFTER_MS = 3 * 60_000;
const MAX_READ_FAILURES = 3;

const LOADING: RunSummaryView = { status: "loading", text: null };

/**
 * Reads the written summary of a finished run, and keeps reading while it is still being written. Reopening a conversation
 * reads it again from the backend, which keeps it with the run.
 */
export function useRunSummary(projectId: string | null, runId: string): RunSummaryView {
  const [view, setView] = useState<RunSummaryView>(LOADING);

  useEffect(() => {
    if (!projectId || !runId) return undefined;
    const abort = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let failures = 0;
    const startedAt = Date.now();
    setView(LOADING);

    const read = async (): Promise<void> => {
      try {
        const summary = await fetchRunSummary(projectId, runId, abort.signal);
        if (abort.signal.aborted) return;
        failures = 0;
        if (summary.status === "succeeded" && summary.text) {
          setView({ status: "ready", text: summary.text });
        } else if (summary.status === "pending") {
          const waited = Date.now() - startedAt;
          if (waited > GIVE_UP_AFTER_MS) {
            setView({ status: "unavailable", text: null });
            return;
          }
          setView({ status: "pending", text: null });
          timer = setTimeout(
            () => void read(),
            waited < FAST_POLL_FOR_MS ? FAST_POLL_MS : SLOW_POLL_MS,
          );
        } else {
          setView({ status: summary.status === "none" ? "none" : "unavailable", text: null });
        }
      } catch {
        if (abort.signal.aborted) return;
        failures += 1;
        if (failures >= MAX_READ_FAILURES) setView({ status: "unavailable", text: null });
        else timer = setTimeout(() => void read(), SLOW_POLL_MS);
      }
    };
    void read();

    return () => {
      abort.abort();
      if (timer) clearTimeout(timer);
    };
  }, [projectId, runId]);

  return view;
}
