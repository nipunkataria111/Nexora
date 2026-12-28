import { useEffect, useState } from "react";

const TICK_MS = 1000;

/**
 * The current time, refreshed every second while `isTicking`, so running steps show a live
 * elapsed time. Null until the first tick, so a screen that is not running never reads the clock.
 */
export function useNow(isTicking: boolean): number | null {
  const [nowMs, setNowMs] = useState<number | null>(null);

  useEffect(() => {
    if (!isTicking) return undefined;
    // The first reading is taken in a timer callback, not synchronously in the effect.
    const startTimerId = setTimeout(() => setNowMs(Date.now()), 0);
    const tickTimerId = setInterval(() => setNowMs(Date.now()), TICK_MS);
    return () => {
      clearTimeout(startTimerId);
      clearInterval(tickTimerId);
    };
  }, [isTicking]);

  return nowMs;
}
