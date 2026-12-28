import { useEffect, useState } from "react";
import { clampDrawerWidth, defaultDrawerWidth } from "./drawerWidth";

/**
 * The document panel's width: half the window, following the window as it changes, until the
 * person chooses a width. A chosen width is kept, within what the window allows.
 */
export function useDrawerWidth() {
  const [viewportWidth, setViewportWidth] = useState(() => window.innerWidth);
  const [chosenWidth, setChosenWidth] = useState<number | null>(null);

  useEffect(() => {
    const handleResize = () => setViewportWidth(window.innerWidth);
    window.addEventListener("resize", handleResize);
    return () => window.removeEventListener("resize", handleResize);
  }, []);

  const width =
    chosenWidth === null
      ? defaultDrawerWidth(viewportWidth)
      : clampDrawerWidth(chosenWidth, viewportWidth);
  return [width, setChosenWidth] as const;
}
