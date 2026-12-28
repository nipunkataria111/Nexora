import { createContext, useContext, useLayoutEffect } from "react";

/** How a page wants the shell around it to look. Pages that ask for nothing get the default. */
export interface ShellLayout {
  /** The page fills the area under the top bar edge to edge and manages its own scrolling. */
  isFullBleed: boolean;
  /** Shows the global search box beside the project switcher. */
  hasGlobalSearch: boolean;
}

export const DEFAULT_SHELL_LAYOUT: ShellLayout = { isFullBleed: false, hasGlobalSearch: false };

export const ShellLayoutContext = createContext<(layout: ShellLayout) => void>(() => undefined);

/**
 * Asks the shell for a layout for as long as the calling page is mounted (set before paint, so
 * the page never flashes in the default layout). The default returns when the page unmounts.
 */
export function useShellLayout({ isFullBleed, hasGlobalSearch }: ShellLayout): void {
  const setShellLayout = useContext(ShellLayoutContext);
  useLayoutEffect(() => {
    setShellLayout({ isFullBleed, hasGlobalSearch });
    return () => setShellLayout(DEFAULT_SHELL_LAYOUT);
  }, [setShellLayout, isFullBleed, hasGlobalSearch]);
}
