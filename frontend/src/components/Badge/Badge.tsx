import type { ReactNode } from "react";
import { joinClassNames } from "../../utils/joinClassNames";
import { Icon, type IconName } from "../Icon";
import styles from "./Badge.module.scss";

export type BadgeTone = "success" | "warning" | "danger" | "info" | "neutral";

interface BadgeProps {
  tone: BadgeTone;
  /** Optional leading status icon (e.g. a check for "Completed"). */
  icon?: IconName;
  children: ReactNode;
}

export function Badge({ tone, icon, children }: BadgeProps) {
  return (
    <span className={joinClassNames(styles.badge, styles[tone])}>
      {icon && <Icon name={icon} size="xs" />}
      {children}
    </span>
  );
}
