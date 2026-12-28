import { useEffect, type RefObject } from "react";

/** Calls `onDismiss` when a pointer press lands outside `containerRef` while `isActive`. */
export function useDismissOnOutsidePointer(
  containerRef: RefObject<HTMLElement | null>,
  isActive: boolean,
  onDismiss: () => void,
): void {
  useEffect(() => {
    if (!isActive) return undefined;

    function handlePointerDown(event: PointerEvent) {
      if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
        onDismiss();
      }
    }

    document.addEventListener("pointerdown", handlePointerDown);
    return () => document.removeEventListener("pointerdown", handlePointerDown);
  }, [containerRef, isActive, onDismiss]);
}
