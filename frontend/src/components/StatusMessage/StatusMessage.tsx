import { Button } from "../Button";
import styles from "./StatusMessage.module.scss";

type StatusMessageProps =
  | { tone: "loading"; message: string }
  | { tone: "error"; message: string; retryLabel?: string; onRetry?: () => void };

/** Inline loading/error state for a region that fetches data. */
export function StatusMessage(props: StatusMessageProps) {
  if (props.tone === "loading") {
    return (
      <p className={styles.loading} role="status">
        {props.message}
      </p>
    );
  }
  return (
    <div className={styles.error} role="alert">
      <span>{props.message}</span>
      {props.onRetry && props.retryLabel && (
        <Button onClick={props.onRetry}>{props.retryLabel}</Button>
      )}
    </div>
  );
}
