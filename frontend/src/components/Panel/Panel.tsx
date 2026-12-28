import { useId, type ReactNode } from "react";
import { joinClassNames } from "../../utils/joinClassNames";
import styles from "./Panel.module.scss";

interface PanelProps {
  title: string;
  subtitle?: ReactNode;
  /** Right-aligned header content: a link, a chip, or buttons. */
  headerActions?: ReactNode;
  /** `flush` removes body padding for edge-to-edge lists. */
  bodySpacing?: "padded" | "flush";
  className?: string;
  /** For screens that need the body to fill the panel (e.g. a scrolling conversation). */
  bodyClassName?: string;
  children: ReactNode;
}

/** White card with a titled header — the standard container for detail sections. */
export function Panel({
  title,
  subtitle,
  headerActions,
  bodySpacing = "padded",
  className,
  bodyClassName,
  children,
}: PanelProps) {
  const titleId = useId();

  return (
    <section aria-labelledby={titleId} className={joinClassNames(styles.panel, className)}>
      <header className={styles.header}>
        <div className={styles.heading}>
          <h2 id={titleId} className={styles.title}>
            {title}
          </h2>
          {subtitle && <p className={styles.subtitle}>{subtitle}</p>}
        </div>
        {headerActions && <div className={styles.headerActions}>{headerActions}</div>}
      </header>
      <div
        className={
          joinClassNames(bodySpacing === "padded" && styles.body, bodyClassName) || undefined
        }
      >
        {children}
      </div>
    </section>
  );
}
