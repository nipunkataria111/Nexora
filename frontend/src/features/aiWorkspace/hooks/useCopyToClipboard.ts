import { useCallback, useEffect, useRef, useState } from "react";

export type CopyStatus = "idle" | "copied" | "failed";

/** How long "Copied" / "Copy failed" stays on the button before it returns to "Copy". */
export const COPY_FEEDBACK_MS = 2_000;

/** Copies text to the clipboard and reports the outcome briefly, so the button can confirm it. */
export function useCopyToClipboard() {
  const [status, setStatus] = useState<CopyStatus>("idle");
  const resetTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(
    () => () => {
      if (resetTimerRef.current) clearTimeout(resetTimerRef.current);
    },
    [],
  );

  const copy = useCallback(async (text: string) => {
    let outcome: CopyStatus;
    try {
      // The Clipboard API is missing outside secure contexts; that is a failed copy, not a crash.
      await navigator.clipboard.writeText(text);
      outcome = "copied";
    } catch {
      outcome = "failed";
    }
    setStatus(outcome);
    if (resetTimerRef.current) clearTimeout(resetTimerRef.current);
    resetTimerRef.current = setTimeout(() => setStatus("idle"), COPY_FEEDBACK_MS);
  }, []);

  return { status, copy };
}
