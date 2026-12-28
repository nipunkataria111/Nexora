import { useEffect, useRef, type RefObject } from "react";

/** How close to the bottom (px) the reader must be for new content to keep pulling them down. */
const PIN_THRESHOLD_PX = 160;

function distanceFromBottom(scroller: HTMLElement): number {
  return scroller.scrollHeight - (scroller.scrollTop + scroller.clientHeight);
}

/**
 * Keeps the newest conversation content in view as it grows, unless the reader has scrolled up
 * to read earlier messages. `forceToLatest` (e.g. the user just sent a message) always scrolls.
 * The conversation scrolls inside `scrollerRef`, not the page.
 */
export function useStickToLatest(
  scrollerRef: RefObject<HTMLElement | null>,
  changeKey: string,
  forceToLatest: boolean,
) {
  const isPinnedRef = useRef(true);

  useEffect(() => {
    const scroller = scrollerRef.current;
    if (!scroller) return undefined;
    function updatePinnedState(currentScroller: HTMLElement) {
      isPinnedRef.current = distanceFromBottom(currentScroller) <= PIN_THRESHOLD_PX;
    }
    const handleScroll = () => updatePinnedState(scroller);
    // A control that resizes content the reader is looking at (a card's Show more) marks itself
    // with `data-keeps-scroll-position`; pressing it lets go of the bottom so the growth below
    // the reader's place does not drag them to the end.
    const handleClick = (event: MouseEvent) => {
      if (event.target instanceof Element && event.target.closest("[data-keeps-scroll-position]")) {
        isPinnedRef.current = false;
      }
    };
    scroller.addEventListener("scroll", handleScroll, { passive: true });
    scroller.addEventListener("click", handleClick, true);
    return () => {
      scroller.removeEventListener("scroll", handleScroll);
      scroller.removeEventListener("click", handleClick, true);
    };
  }, [scrollerRef]);

  // Content that grows or a viewport that changes size (the page settling into its layout, a
  // streaming reply) keeps a reader who is at the bottom at the bottom.
  useEffect(() => {
    const scroller = scrollerRef.current;
    if (!scroller || typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(() => {
      if (isPinnedRef.current) scroller.scrollTop = scroller.scrollHeight;
    });
    observer.observe(scroller);
    if (scroller.firstElementChild) observer.observe(scroller.firstElementChild);
    return () => observer.disconnect();
  }, [scrollerRef]);

  useEffect(() => {
    const scroller = scrollerRef.current;
    if (forceToLatest) isPinnedRef.current = true;
    if (!scroller || !isPinnedRef.current || typeof scroller.scrollTo !== "function") return;
    const prefersReducedMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    scroller.scrollTo({
      top: scroller.scrollHeight,
      behavior: prefersReducedMotion ? "auto" : "smooth",
    });
  }, [scrollerRef, changeKey, forceToLatest]);
}
