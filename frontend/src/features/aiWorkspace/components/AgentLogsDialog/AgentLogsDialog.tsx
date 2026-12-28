import { Button } from "../../../../components/Button";
import { Modal } from "../../../../components/Modal";
import type { JournalEntry } from "../../types";
import styles from "./AgentLogsDialog.module.scss";

interface AgentLogsDialogProps {
  /** The step (or agent) whose log is shown. */
  stepName: string;
  runDisplayId: string;
  /** The run's journal entries that belong to the step, in order. */
  entries: readonly JournalEntry[];
  onClose: () => void;
}

function formatEntryTime(timestamp: string | undefined): string {
  if (!timestamp) return "";
  const parsedTime = new Date(timestamp);
  return Number.isNaN(parsedTime.getTime()) ? timestamp : parsedTime.toLocaleTimeString();
}

/**
 * The run journal entries recorded for one step. The journal is the only log the platform keeps
 * per run (see docs/backend-integration-gaps.md); it is shown as recorded.
 */
export function AgentLogsDialog({
  stepName,
  runDisplayId,
  entries,
  onClose,
}: AgentLogsDialogProps) {
  return (
    <Modal
      title={`${stepName} logs`}
      subtitle={`Execution ${runDisplayId}`}
      closeLabel="Close logs"
      onClose={onClose}
      footerEnd={<Button onClick={onClose}>Close</Button>}
    >
      {entries.length === 0 ? (
        <p className={styles.empty}>
          No log entries are recorded for this step yet. The platform only records events the run
          reports.
        </p>
      ) : (
        <ol className={styles.entries} aria-label={`Log of ${stepName}`}>
          {entries.map((entry) => (
            <li key={entry.sequence} className={styles.entry}>
              <div className={styles.entryHeader}>
                <span className={styles.type}>{entry.type}</span>
                <span className={styles.time}>
                  #{entry.sequence} {formatEntryTime(entry.timestamp)}
                </span>
              </div>
              {Object.keys(entry.data).length > 0 && (
                <dl className={styles.data}>
                  {Object.entries(entry.data)
                    .filter(([fieldName]) => fieldName !== "stepId")
                    .map(([fieldName, fieldValue]) => (
                      <div key={fieldName} className={styles.field}>
                        <dt className={styles.fieldName}>{fieldName}</dt>
                        <dd className={styles.fieldValue}>{fieldValue}</dd>
                      </div>
                    ))}
                </dl>
              )}
            </li>
          ))}
        </ol>
      )}
    </Modal>
  );
}
