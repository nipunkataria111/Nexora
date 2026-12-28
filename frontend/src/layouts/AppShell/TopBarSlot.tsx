import { useContext, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { TopBarSlotContext } from "./TopBarSlotContext";

/** Renders `children` in the top bar for as long as the calling page is mounted; nothing without a shell. */
export function TopBarPortal({ children }: { children: ReactNode }) {
  const slot = useContext(TopBarSlotContext);
  return slot ? createPortal(children, slot) : null;
}
