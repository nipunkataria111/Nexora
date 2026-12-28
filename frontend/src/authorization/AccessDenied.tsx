import type { ReactNode } from "react";
import { Icon } from "../components/Icon";
import styles from "./AccessDenied.module.scss";

interface AccessDeniedProps {
  title?: string;
  message?: string;
  /** Optional way out, e.g. a link to a page the user can open. */
  action?: ReactNode;
}

/** The forbidden state: shown in place of a page or panel the user may not use. */
export function AccessDenied({
  title = "You don't have access to this page",
  message = "Your account isn't allowed to use this area. If you think it should be, ask an administrator to grant you access.",
  action,
}: AccessDeniedProps) {
  return (
    <section className={styles.card} role="alert">
      <Icon name="lock" size="3xl" className={styles.icon} />
      <h1 className={styles.title}>{title}</h1>
      <p className={styles.message}>{message}</p>
      {action}
    </section>
  );
}
