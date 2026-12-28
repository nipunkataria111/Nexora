import { useCallback, useEffect, useState } from "react";
import { toAppError } from "../../../errors";
import { fetchSystemLimits } from "../api/systemLimitsApi";
import type { SystemLimits } from "../types";

export type SystemLimitsState =
  | { status: "loading" }
  | { status: "ready"; limits: SystemLimits }
  | { status: "failed"; message: string };

/** The system limits as the backend holds them. `replace` shows a saved set without asking again. */
export function useSystemLimits() {
  const [state, setState] = useState<SystemLimitsState>({ status: "loading" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const abortController = new AbortController();
    fetchSystemLimits(abortController.signal).then(
      (limits) => setState({ status: "ready", limits }),
      (thrownError) => {
        if (abortController.signal.aborted) return;
        setState({ status: "failed", message: toAppError(thrownError).message });
      },
    );
    return () => abortController.abort();
  }, [attempt]);

  const reload = useCallback(() => {
    setState({ status: "loading" });
    setAttempt((previousAttempt) => previousAttempt + 1);
  }, []);
  const replace = useCallback((limits: SystemLimits) => setState({ status: "ready", limits }), []);

  return { state, reload, replace };
}
