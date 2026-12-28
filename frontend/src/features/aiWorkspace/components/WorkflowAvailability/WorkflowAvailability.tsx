import { Link } from "react-router";
import { StatusMessage } from "../../../../components/StatusMessage";
import { ROUTE_PATHS } from "../../../../router/routePaths";
import styles from "./WorkflowAvailability.module.scss";

interface WorkflowAvailabilityProps {
  workflowCount: number;
  /** The project's inactive workflows, which aren't offered. */
  inactiveCount: number;
  isLoading: boolean;
  errorMessage: string | null;
  onRetry: () => void;
}

/** Under the chat box: why the workflow selector has nothing to offer, or nothing when it has. */
export function WorkflowAvailability({
  workflowCount,
  inactiveCount,
  isLoading,
  errorMessage,
  onRetry,
}: WorkflowAvailabilityProps) {
  if (isLoading) return <StatusMessage tone="loading" message="Loading workflows..." />;
  if (errorMessage) {
    return (
      <StatusMessage tone="error" message={errorMessage} retryLabel="Try again" onRetry={onRetry} />
    );
  }
  if (workflowCount > 0) return null;
  if (inactiveCount > 0) {
    return (
      <p className={styles.empty}>
        {inactiveCount === 1
          ? "This project's workflow is inactive."
          : `This project's ${inactiveCount} workflows are inactive.`}{" "}
        <Link to={ROUTE_PATHS.workflows}>Activate one in Workflows</Link> to run it here.
      </p>
    );
  }
  return <p className={styles.empty}>No workflows are available for this project.</p>;
}
