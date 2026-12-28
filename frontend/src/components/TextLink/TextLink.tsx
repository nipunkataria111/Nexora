import type { ReactNode } from "react";
import { Link, type To } from "react-router";
import { joinClassNames } from "../../utils/joinClassNames";
import { Icon } from "../Icon";
import styles from "./TextLink.module.scss";

interface TextLinkProps {
  to: To;
  /** Shows a trailing → for "go to another area" links. */
  hasArrow?: boolean;
  /** Accessible name when the visible text alone is ambiguous (e.g. several "View" links). */
  label?: string;
  className?: string;
  children: ReactNode;
}

export function TextLink({ to, hasArrow = false, label, className, children }: TextLinkProps) {
  return (
    <Link to={to} aria-label={label} className={joinClassNames(styles.link, className)}>
      {children}
      {hasArrow && <Icon name="arrow-right" size="xs" />}
    </Link>
  );
}
