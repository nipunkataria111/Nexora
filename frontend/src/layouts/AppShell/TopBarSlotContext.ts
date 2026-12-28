import { createContext } from "react";

/** The place in the top bar, beside the project switcher, that a page may put its own controls in. */
export const TopBarSlotContext = createContext<HTMLElement | null>(null);
