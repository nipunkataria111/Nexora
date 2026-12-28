import { useId, useLayoutEffect, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useBodyScrollLock } from "../../hooks/useBodyScrollLock";
import { useFocusTrap } from "../../hooks/useFocusTrap";
import { joinClassNames } from "../../utils/joinClassNames";
import { IconButton } from "../IconButton";
import styles from "./Modal.module.scss";

export type ModalVariant = "dialog" | "drawer";
export type ModalSize = "md" | "sm" | "lg";

interface ModalProps {
  /** `dialog` is centered over a dimmed backdrop; `drawer` slides in from the right edge. */
  variant?: ModalVariant;
  /** Dialog width: `md` (720px, default), `sm` (560px) for short forms, `lg` (960px) for dense content. */
  size?: ModalSize;
  title: string;
  /** Rendered under the title — a description paragraph or a row of badges. */
  subtitle?: ReactNode;
  closeLabel: string;
  onClose: () => void;
  footerStart?: ReactNode;
  footerEnd?: ReactNode;
  children: ReactNode;
  /** A drawer's width in px in place of the default; it never exceeds the window. */
  drawerWidth?: number;
  /** A control on the panel's edge, such as a resize handle. */
  edgeHandle?: ReactNode;
}

export function Modal({
  variant = "dialog",
  size = "md",
  title,
  subtitle,
  closeLabel,
  onClose,
  footerStart,
  footerEnd,
  children,
  drawerWidth,
  edgeHandle,
}: ModalProps) {
  const panelRef = useRef<HTMLDivElement>(null);
  const titleId = useId();

  useBodyScrollLock(true);
  useFocusTrap(panelRef, onClose);
  // Before paint, so the panel never shows at the default width first.
  useLayoutEffect(() => {
    if (drawerWidth) panelRef.current?.style.setProperty("max-width", `${drawerWidth}px`);
  }, [drawerWidth]);

  return createPortal(
    <div className={joinClassNames(styles.backdrop, styles[`backdrop-${variant}`])}>
      <div
        className={styles.dismissArea}
        aria-hidden="true"
        onClick={onClose}
        data-testid="modal-dismiss-area"
      />
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className={joinClassNames(
          styles.panel,
          styles[`panel-${variant}`],
          variant === "dialog" && size === "sm" && styles.panelSmall,
          variant === "dialog" && size === "lg" && styles.panelLarge,
          Boolean(edgeHandle) && styles.panelResizable,
        )}
      >
        <header className={styles.header}>
          <div className={styles.heading}>
            <h2 id={titleId} className={styles.title}>
              {title}
            </h2>
            {subtitle && <div className={styles.subtitle}>{subtitle}</div>}
          </div>
          <IconButton
            icon="close"
            iconSize="xl"
            variant="dismiss"
            label={closeLabel}
            onClick={onClose}
          />
        </header>
        <div className={styles.body}>{children}</div>
        {(footerStart || footerEnd) && (
          <footer className={styles.footer}>
            {footerStart && <div className={styles.footerStart}>{footerStart}</div>}
            {footerEnd}
          </footer>
        )}
        {/* Last, so that opening still focuses the close button. */}
        {edgeHandle}
      </div>
    </div>,
    document.body,
  );
}
