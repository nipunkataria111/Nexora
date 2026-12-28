import { formatClockTime } from "../historyLabels";
import type { JournalEvent } from "../types";
import { ValueBlock } from "./ValueBlock";
import styles from "./JournalEventList.module.scss";

interface JournalEventListProps {
  events: readonly JournalEvent[];
}

/** Raw journal events in order: sequence, type, time and the data the backend recorded. */
export function JournalEventList({ events }: JournalEventListProps) {
  if (events.length === 0) return <p className={styles.empty}>No events were recorded.</p>;

  return (
    <ol className={styles.list}>
      {events.map((event) => {
        const dataEntries = Object.entries(event.data);
        return (
          <li key={event.sequence} className={styles.event}>
            <div className={styles.heading}>
              <span className={styles.sequence}>#{event.sequence}</span>
              <span className={styles.type}>{event.type}</span>
              <span className={styles.time}>{formatClockTime(event.timestamp)}</span>
            </div>
            {dataEntries.length > 0 && (
              <dl className={styles.data}>
                {dataEntries.map(([key, value]) => (
                  <div key={key} className={styles.entry}>
                    <dt className={styles.key}>{key}</dt>
                    <dd className={styles.value}>
                      <ValueBlock value={value} />
                    </dd>
                  </div>
                ))}
              </dl>
            )}
          </li>
        );
      })}
    </ol>
  );
}
