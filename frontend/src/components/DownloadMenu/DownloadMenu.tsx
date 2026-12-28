import { useCallback, useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { Button } from "../Button";
import type { IconName } from "../Icon";
import { useDismissOnOutsidePointer } from "../../hooks/useDismissOnOutsidePointer";
import styles from "./DownloadMenu.module.scss";

export interface DownloadChoice {
  id: string;
  label: string;
  /** The file type this choice saves, e.g. ".pdf". */
  fileType: string;
  onSelect: () => void;
}

interface DownloadMenuProps {
  /** The text of the button that opens the menu. */
  label: string;
  /** The button's accessible name, where `label` alone does not say which file. */
  triggerLabel?: string;
  /** What the menu is called by assistive technology. */
  menuLabel: string;
  choices: readonly DownloadChoice[];
  /** A file is being prepared: the menu cannot be opened again until it is done. */
  isBusy?: boolean;
  /** The icon on the button that opens the menu. */
  icon?: IconName;
}

/**
 * A download button that offers the file types to save as. Keyboard: Enter, Space or ArrowDown
 * opens it; ArrowUp, ArrowDown, Home and End move; Enter chooses; Escape closes.
 */
export function DownloadMenu({
  label,
  triggerLabel,
  menuLabel,
  choices,
  isBusy = false,
  icon = "file",
}: DownloadMenuProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const menuId = useId();
  const [isOpen, setIsOpen] = useState(false);

  const close = useCallback(() => setIsOpen(false), []);
  useDismissOnOutsidePointer(containerRef, isOpen, close);

  useEffect(() => {
    if (isOpen) menuRef.current?.querySelector<HTMLElement>("[role='menuitem']")?.focus();
  }, [isOpen]);

  function closeAndReturnFocus() {
    setIsOpen(false);
    triggerRef.current?.focus();
  }

  function choose(choice: DownloadChoice) {
    closeAndReturnFocus();
    choice.onSelect();
  }

  function handleTriggerKeyDown(event: KeyboardEvent<HTMLButtonElement>) {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setIsOpen(true);
    } else if (event.key === "Escape" && isOpen) {
      event.stopPropagation();
      close();
    }
  }

  function handleMenuKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const items = Array.from(
      menuRef.current?.querySelectorAll<HTMLElement>("[role='menuitem']") ?? [],
    );
    const currentIndex = items.indexOf(document.activeElement as HTMLElement);
    const movements: Record<string, number> = {
      ArrowDown: (currentIndex + 1) % items.length,
      ArrowUp: (currentIndex - 1 + items.length) % items.length,
      Home: 0,
      End: items.length - 1,
    };
    if (event.key === "Escape") {
      event.preventDefault();
      // Escape closes the menu only, not a dialog the menu is in.
      event.stopPropagation();
      closeAndReturnFocus();
    } else if (event.key === "Tab") {
      close();
    } else if (event.key in movements) {
      event.preventDefault();
      items[movements[event.key]]?.focus();
    }
  }

  return (
    <div className={styles.container} ref={containerRef}>
      <Button
        ref={triggerRef}
        size="sm"
        variant="ghost"
        leadingIcon={icon}
        isLoading={isBusy}
        aria-label={triggerLabel}
        aria-haspopup="menu"
        aria-expanded={isOpen}
        aria-controls={isOpen ? menuId : undefined}
        onClick={() => setIsOpen((wasOpen) => !wasOpen)}
        onKeyDown={handleTriggerKeyDown}
      >
        {label}
      </Button>
      {isOpen && (
        <div
          id={menuId}
          ref={menuRef}
          className={styles.menu}
          role="menu"
          aria-label={menuLabel}
          tabIndex={-1}
          onKeyDown={handleMenuKeyDown}
        >
          {choices.map((choice) => (
            <button
              key={choice.id}
              type="button"
              role="menuitem"
              className={styles.item}
              onClick={() => choose(choice)}
            >
              {choice.label}
              <span className={styles.fileType}>{choice.fileType}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
