import { useCallback, useEffect, useRef, useState } from "react";
import { toAppError } from "../../../errors";

export type AsyncResourceState<TData> =
  | { status: "idle"; data: null; errorMessage: null }
  | { status: "loading"; data: null; errorMessage: null }
  | { status: "succeeded"; data: TData; errorMessage: null }
  | { status: "failed"; data: null; errorMessage: string };

export type ResourceLoader<TData> = (signal: AbortSignal) => Promise<TData>;

const IDLE: AsyncResourceState<never> = { status: "idle", data: null, errorMessage: null };
const LOADING: AsyncResourceState<never> = { status: "loading", data: null, errorMessage: null };

interface OwnedState<TData> {
  /** The loader this state answers; a state for any other loader is stale and never exposed. */
  owner: ResourceLoader<TData> | null;
  state: AsyncResourceState<TData>;
}

/**
 * Loads one read-only resource. `load` must be stable (`useMemo`/`useCallback`): a new function
 * means a different resource (another project, workflow or run), so the previous request is
 * aborted and its answer ignored, and the old data is never shown for the new resource. A null
 * `load` means "nothing to load yet". `reload` shows the loading state again; `refresh` re-reads
 * quietly (the data stays on screen and a failure keeps it), which is what polling needs.
 */
export function useAsyncResource<TData>(load: ResourceLoader<TData> | null) {
  const [owned, setOwned] = useState<OwnedState<TData>>({ owner: null, state: IDLE });
  const [requestCount, setRequestCount] = useState(0);
  const isQuietRefresh = useRef(false);

  useEffect(() => {
    if (!load) {
      setOwned({ owner: null, state: IDLE });
      return;
    }
    const isQuiet = isQuietRefresh.current;
    isQuietRefresh.current = false;
    const controller = new AbortController();
    const keepsData = (previous: OwnedState<TData>) =>
      isQuiet && previous.owner === load && previous.state.status === "succeeded";
    setOwned((previous) => (keepsData(previous) ? previous : { owner: load, state: LOADING }));
    load(controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return;
        setOwned({ owner: load, state: { status: "succeeded", data, errorMessage: null } });
      })
      .catch((loadError: unknown) => {
        if (controller.signal.aborted) return;
        const errorMessage = toAppError(loadError).message;
        setOwned((previous) =>
          keepsData(previous)
            ? previous
            : { owner: load, state: { status: "failed", data: null, errorMessage } },
        );
      });
    return () => controller.abort();
  }, [load, requestCount]);

  const reload = useCallback(() => {
    isQuietRefresh.current = false;
    setRequestCount((count) => count + 1);
  }, []);

  const refresh = useCallback(() => {
    isQuietRefresh.current = true;
    setRequestCount((count) => count + 1);
  }, []);

  const state: AsyncResourceState<TData> = !load
    ? IDLE
    : owned.owner === load
      ? owned.state
      : LOADING;
  return { ...state, reload, refresh };
}
