import type { ReactNode } from "react";
import { Link } from "react-router";
import { Icon } from "../../../components/Icon";
import styles from "./PageHeader.module.scss";

/** A plain label, or a label that links back to an ancestor page. */
export type BreadcrumbItem = string | { label: string; to: string; state?: unknown };

interface PageHeaderProps {
  breadcrumbTrail: readonly BreadcrumbItem[];
  title: string;
  /** Rendered inline after the title (e.g. a status or "Agent-Specific Copy" badge). */
  titleAdornment?: ReactNode;
  description?: string;
  actions?: ReactNode;
}

export function PageHeader({
  breadcrumbTrail,
  title,
  titleAdornment,
  description,
  actions,
}: PageHeaderProps) {
  const lastCrumbIndex = breadcrumbTrail.length - 1;

  return (
    <header className={styles.pageHeader}>
      <nav aria-label="Breadcrumb">
        <ol className={styles.breadcrumb}>
          {breadcrumbTrail.map((crumb, crumbIndex) => {
            const crumbLabel = typeof crumb === "string" ? crumb : crumb.label;
            const isCurrent = crumbIndex === lastCrumbIndex;
            return (
              // Breadcrumbs are a fixed path for the page, so position identifies each crumb.
              <li key={`${crumbIndex}-${crumbLabel}`} className={styles.crumb}>
                {crumbIndex > 0 && (
                  <Icon name="breadcrumb-chevron" size="xs" className={styles.crumbSeparator} />
                )}
                {typeof crumb !== "string" && !isCurrent ? (
                  <Link to={crumb.to} state={crumb.state} className={styles.crumbLink}>
                    {crumbLabel}
                  </Link>
                ) : (
                  <span
                    className={isCurrent ? styles.currentCrumb : undefined}
                    aria-current={isCurrent ? "page" : undefined}
                  >
                    {crumbLabel}
                  </span>
                )}
              </li>
            );
          })}
        </ol>
      </nav>
      <div className={styles.titleRow}>
        <div className={styles.titleBlock}>
          <div className={styles.titleLine}>
            <h1 className={styles.title}>{title}</h1>
            {titleAdornment}
          </div>
          {description && <p className={styles.description}>{description}</p>}
        </div>
        {actions && <div className={styles.actions}>{actions}</div>}
      </div>
    </header>
  );
}
