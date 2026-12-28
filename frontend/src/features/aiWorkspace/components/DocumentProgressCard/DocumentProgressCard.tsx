import { useId } from "react";
import { Icon, type IconName } from "../../../../components/Icon";
import { joinClassNames } from "../../../../utils/joinClassNames";
import { formatFileSize } from "../../attachmentRules";
import {
  describeDocumentActivity,
  DOCUMENT_PHASE_LABELS,
  listDocumentSteps,
  measureDocumentProgress,
} from "../../documents/describeDocumentProgress";
import type { DocumentProgress, DocumentStageState } from "../../documents/documentPipeline";
import { ASSISTANT_NAME } from "../../thread/workspaceCopy";
import { AgentCard } from "../AgentCard/AgentCard";
import styles from "./DocumentProgressCard.module.scss";

const STEP_STATE_LABELS: Record<DocumentStageState, string> = {
  done: "done",
  active: "in progress",
  waiting: "to do",
  failed: "failed",
};

const STEP_ICONS: Partial<Record<DocumentStageState, IconName>> = {
  done: "check",
  active: "loader",
  failed: "alert-triangle",
};

function DocumentRow({ document }: { document: DocumentProgress }) {
  const steps = listDocumentSteps(document);
  const percent = measureDocumentProgress(document);
  return (
    <li className={styles.document}>
      <div className={styles.documentHeader}>
        <Icon name="file-attachment" size="md" className={styles.fileIcon} />
        <span className={styles.fileName} title={document.fileName}>
          {document.fileName}
        </span>
        {document.sizeBytes !== null && (
          <span className={styles.fileSize}>{formatFileSize(document.sizeBytes)}</span>
        )}
        <span className={joinClassNames(styles.badge, styles[document.phase])}>
          {DOCUMENT_PHASE_LABELS[document.phase]}
        </span>
      </div>

      <div className={styles.progressRow}>
        <progress
          className={joinClassNames(
            styles.track,
            document.phase === "failed" && styles.trackFailed,
          )}
          aria-label={`${document.fileName} progress`}
          max={100}
          value={percent}
        />
        <span className={styles.percent}>{percent}%</span>
      </div>
      <p className={styles.activity}>{describeDocumentActivity(document)}</p>

      <ol className={styles.steps} aria-label={`Steps for ${document.fileName}`}>
        {steps.map((step, index) => {
          const icon = STEP_ICONS[step.state];
          return (
            // Steps are a fixed sequence for the document; labels may repeat across services.
            <li
              key={`${index}-${step.label}`}
              className={joinClassNames(styles.step, styles[step.state])}
            >
              <span className={styles.marker} aria-hidden="true">
                {icon && (
                  <Icon
                    name={icon}
                    size="xs"
                    className={step.state === "active" ? styles.spinner : undefined}
                  />
                )}
              </span>
              <span className={styles.stepLabel}>{step.label}</span>
              <span className={styles.visuallyHidden}>: {STEP_STATE_LABELS[step.state]}</span>
            </li>
          );
        })}
      </ol>
    </li>
  );
}

interface DocumentProgressPanelProps {
  documents: readonly DocumentProgress[];
  /** What waits for the documents, e.g. "The workflow starts" or "Your answer is sent". */
  waitingAction: string;
}

/**
 * Documents being made searchable: each with its size, where it is (upload, the knowledge base's
 * own stages, ready), and how far along.
 */
export function DocumentProgressPanel({ documents, waitingAction }: DocumentProgressPanelProps) {
  const readyCount = documents.filter((document) => document.phase === "ready").length;
  const titleId = useId();
  return (
    <section className={styles.card} aria-labelledby={titleId}>
      <header className={styles.header}>
        <span className={styles.headerIcon} aria-hidden="true">
          <Icon name="book-open" size="md" />
        </span>
        <div className={styles.headerText}>
          <h3 id={titleId} className={styles.title}>
            Preparing your {documents.length === 1 ? "document" : "documents"}
          </h3>
          <p className={styles.subtitle}>
            {waitingAction} once {documents.length === 1 ? "it is" : "every document is"} ready for
            the agents to search.
          </p>
        </div>
        <span className={styles.count} aria-live="polite">
          {readyCount} of {documents.length} ready
        </span>
      </header>
      <ul className={styles.documents} aria-label="Documents">
        {documents.map((document) => (
          <DocumentRow key={document.fileName} document={document} />
        ))}
      </ul>
    </section>
  );
}

/** The documents attached to a request, made searchable before its workflow starts. */
export function DocumentProgressCard({ documents }: { documents: readonly DocumentProgress[] }) {
  return (
    <AgentCard card={{ label: ASSISTANT_NAME, paragraphs: [] }} bare>
      <DocumentProgressPanel documents={documents} waitingAction="The workflow starts" />
    </AgentCard>
  );
}
