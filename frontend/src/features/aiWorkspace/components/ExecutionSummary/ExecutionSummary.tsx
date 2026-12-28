import { useAppSelector } from "../../../../store/hooks";
import { selectActiveProjectId } from "../../../projects";
import { useRunSummary } from "../../hooks/useRunSummary";
import { RUN_SUMMARY_PENDING, RUN_SUMMARY_UNAVAILABLE } from "../../thread/workspaceCopy";
import { MarkdownContent } from "../MarkdownContent/MarkdownContent";
import styles from "./ExecutionSummary.module.scss";

/**
 * What a finished run did, written by the model from the run's own record and kept with the run. While it is being written the
 * thread says so; if it could not be written it says that, and never shows made-up text in its place.
 */
export function ExecutionSummary({ runId }: { runId: string }) {
  const projectId = useAppSelector(selectActiveProjectId);
  const summary = useRunSummary(projectId, runId);

  switch (summary.status) {
    case "ready":
      return (
        <div className={styles.summary} data-testid="run-summary">
          <MarkdownContent markdown={summary.text} />
        </div>
      );
    case "pending":
      return (
        <div className={`${styles.summary} ${styles.quiet}`} role="status">
          {RUN_SUMMARY_PENDING}
        </div>
      );
    case "unavailable":
      return <div className={`${styles.summary} ${styles.quiet}`}>{RUN_SUMMARY_UNAVAILABLE}</div>;
    default:
      return null;
  }
}
