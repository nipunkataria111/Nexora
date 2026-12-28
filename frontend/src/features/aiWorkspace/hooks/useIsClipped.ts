import { useLayoutEffect, useRef, useState } from "react";

// Sub-pixel rounding can make an element that fits look a pixel short.
const CLIP_TOLERANCE_PX = 2;

/**
 * Tells whether an element's content is taller than the element itself, which is the case when a
 * `max-height` cuts it off. It keeps watching while `isMeasuring`, so the answer follows the
 * content as it reflows; otherwise it keeps the last answer (an expanded element never looks clipped).
 */
export function useIsClipped(isMeasuring: boolean, contentKey: unknown) {
  const elementRef = useRef<HTMLDivElement>(null);
  const [isClipped, setIsClipped] = useState(false);

  useLayoutEffect(() => {
    const element = elementRef.current;
    if (!element || !isMeasuring) return;

    function measure() {
      if (!element) return;
      setIsClipped(element.scrollHeight > element.clientHeight + CLIP_TOLERANCE_PX);
    }
    measure();

    if (typeof ResizeObserver === "undefined") return;
    // The element's own size is capped, so it is the content inside that changes with the width.
    const observer = new ResizeObserver(measure);
    if (element.firstElementChild) observer.observe(element.firstElementChild);
    return () => observer.disconnect();
  }, [isMeasuring, contentKey]);

  return { elementRef, isClipped };
}
