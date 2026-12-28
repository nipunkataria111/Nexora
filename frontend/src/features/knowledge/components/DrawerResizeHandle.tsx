import type { KeyboardEvent, PointerEvent } from "react";
import { clampDrawerWidth, DRAWER_KEY_STEP, DRAWER_MIN_WIDTH, maxDrawerWidth } from "./drawerWidth";
import styles from "./DrawerResizeHandle.module.scss";

interface DrawerResizeHandleProps {
  width: number;
  onResize: (width: number) => void;
}

/** The drawer's left border: drag it, or focus it and use the arrow keys, Home and End. */
export function DrawerResizeHandle({ width, onResize }: DrawerResizeHandleProps) {
  function handlePointerDown(event: PointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return;
    // No text selection while dragging.
    event.preventDefault();
    event.currentTarget.focus();
    // The drag keeps reaching the handle when the pointer leaves it, and never clicks the page behind.
    event.currentTarget.setPointerCapture?.(event.pointerId);
  }

  function handlePointerMove(event: PointerEvent<HTMLDivElement>) {
    if (!event.currentTarget.hasPointerCapture?.(event.pointerId)) return;
    // The drawer sits against the right edge, so its width is what is right of the pointer.
    onResize(clampDrawerWidth(window.innerWidth - event.clientX));
  }

  function handleKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const current = clampDrawerWidth(width);
    const widths: Record<string, number> = {
      ArrowLeft: current + DRAWER_KEY_STEP,
      ArrowRight: current - DRAWER_KEY_STEP,
      Home: DRAWER_MIN_WIDTH,
      End: maxDrawerWidth(),
    };
    if (!(event.key in widths)) return;
    event.preventDefault();
    onResize(clampDrawerWidth(widths[event.key]));
  }

  return (
    // A focusable separator is a widget (WAI-ARIA "window splitter"), which the lint rules miss.
    // eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions
    <div
      role="separator"
      // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
      tabIndex={0}
      aria-label="Resize document panel"
      aria-orientation="vertical"
      aria-valuenow={width}
      aria-valuemin={DRAWER_MIN_WIDTH}
      aria-valuemax={maxDrawerWidth()}
      className={styles.handle}
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onKeyDown={handleKeyDown}
    />
  );
}
