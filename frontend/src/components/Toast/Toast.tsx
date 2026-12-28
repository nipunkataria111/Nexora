import { useEffect } from "react";
import { joinClassNames } from "../../utils/joinClassNames";
import { IconButton } from "../IconButton";
import styles from "./Toast.module.scss";

export type ToastTone = "success" | "error";

interface ToastProps {
  message: string;
  tone: ToastTone;
  dismissLabel: string;
  autoDismissMs?: number;
  onDismiss: () => void;
}

export function Toast({
  message,
  tone,
  dismissLabel,
  autoDismissMs = 4000,
  onDismiss,
}: ToastProps) {
  useEffect(() => {
    const dismissTimer = setTimeout(onDismiss, autoDismissMs);
    return () => clearTimeout(dismissTimer);
  }, [autoDismissMs, onDismiss]);

  return (
    <div
      className={joinClassNames(styles.toast, styles[tone])}
      role={tone === "error" ? "alert" : "status"}
    >
      <span className={styles.message}>{message}</span>
      <IconButton
        icon="close"
        iconSize="lg"
        variant="dismiss"
        label={dismissLabel}
        onClick={onDismiss}
      />
    </div>
  );
}
