import { useMemo, useRef, useState } from "react";
import { Badge } from "../../../components/Badge";
import { Button } from "../../../components/Button";
import { DefinitionList } from "../../../components/DefinitionList";
import { DownloadMenu } from "../../../components/DownloadMenu";
import { Icon } from "../../../components/Icon";
import { Modal } from "../../../components/Modal";
import { StatusMessage } from "../../../components/StatusMessage";
import { formatDateTime, formatInteger } from "../../../utils/formatters";
import { ApproveToKnowledge } from "../../aiWorkspace/components/ApproveToKnowledge/ApproveToKnowledge";
import { useOutputDownload } from "../../aiWorkspace/hooks/useOutputDownload";
import { prepareOutput } from "../../aiWorkspace/outputFormat";
import {
  formatElapsed,
  getRunStatusDisplay,
  isActiveRunStatus,
  STEP_STATUS_DISPLAY,
} from "../historyLabels";
import { resolveUserName, type UserNames } from "../api/historyApi";
import { buildRunOutputText } from "../journal/buildRunOutputText";
import type { RunReference } from "../../aiWorkspace/types";
import type {
  JournalStepStatus,
  RunJournalModel,
  RunOutput,
  RunRequest,
  WorkflowRun,
} from "../types";
import { HistorySkeleton } from "./HistorySkeleton";
import { JournalEventList } from "./JournalEventList";
import { JournalStepCard } from "./JournalStepCard";
import styles from "./RunJournal.module.scss";
import { ValueBlock } from "./ValueBlock";

const STEP_STATUS_ORDER: JournalStepStatus[] = [
  "completed",
  "running",
  "failed",
  "incomplete",
  "skipped",
];

interface RunJournalProps {
  projectId: string;
  run: WorkflowRun;
  userNames: UserNames;
  model: RunJournalModel | null;
  isLoading: boolean;
  errorMessage: string | null;
  onReload: () => void;
  onClose: () => void;
}

/**
 * The selected run's details, in a dialog over the runs list: a summary, what the whole run
 * produced, the steps in the order they ran (each opening to its input, output, tools and raw
 * events) and the run-level events. Remount per run (`key`) so one run's expanded steps never
 * carry over to another.
 */
export function RunJournal({
  projectId,
  run,
  userNames,
  model,
  isLoading,
  errorMessage,
  onReload,
  onClose,
}: RunJournalProps) {
  const [expansionByStep, setExpansionByStep] = useState<Record<string, boolean>>({});
  const runStatus = getRunStatusDisplay(run.status);

  // Steps that need attention open on their own; the reader's choice wins from then on.
  function isStepExpanded(key: string, status: JournalStepStatus): boolean {
    return expansionByStep[key] ?? (status === "failed" || status === "running");
  }

  function setAllExpanded(isExpanded: boolean) {
    if (!model) return;
    setExpansionByStep(Object.fromEntries(model.steps.map((step) => [step.key, isExpanded])));
  }

  function renderBody() {
    if (isLoading) return <HistorySkeleton label="Loading execution journal" rows={5} />;
    if (errorMessage) {
      return (
        <div className={styles.state}>
          <StatusMessage
            tone="error"
            message={errorMessage}
            retryLabel="Try again"
            onRetry={onReload}
          />
        </div>
      );
    }
    if (!model || model.eventCount === 0) {
      return (
        <p className={styles.state}>
          No journal entries were recorded for this run.
          {runStatus.label === "Pending" ? " It has not started yet." : ""}
        </p>
      );
    }

    const statusCounts = STEP_STATUS_ORDER.map((status) => ({
      status,
      count: model.steps.filter((step) => step.status === status).length,
    })).filter(({ count }) => count > 0);

    return (
      <div className={styles.content}>
        <DefinitionList
          label="Run summary"
          columns={3}
          items={[
            { term: "Status", description: <Badge tone={runStatus.tone}>{runStatus.label}</Badge> },
            { term: "Started", description: formatDateTime(run.createdAt) },
            { term: "Duration", description: formatElapsed(run.durationSeconds) },
            {
              term: "Run by",
              description: run.runBy || run.runByName ? resolveUserName(run, userNames) : "—",
            },
            { term: "Steps", description: String(model.steps.length) },
            {
              term: "Tokens",
              description: model.tokenUsage
                ? `${formatInteger(model.tokenUsage.totalTokens)} (${formatInteger(model.tokenUsage.inputTokens)} in · ${formatInteger(model.tokenUsage.outputTokens)} out)`
                : "Not reported",
            },
            { term: "Journal events", description: String(model.eventCount) },
          ]}
        />

        {model.failure && (
          <div className={styles.failure} role="alert">
            <strong>
              {model.failure.stepName ? `Failed at ${model.failure.stepName}` : "Run failed"}
              {model.failure.code ? ` · ${model.failure.code}` : ""}
            </strong>
            {model.failure.message && <span>{model.failure.message}</span>}
          </div>
        )}

        {model.request && <RunRequestSection request={model.request} />}

        <RunOutputSection
          output={model.output}
          isRunActive={isActiveRunStatus(run.status)}
          approvalRun={runStatus.label === "Completed" ? { projectId, runId: run.id } : null}
        />

        {model.steps.length === 0 ? (
          <p className={styles.muted}>
            This run has no step records. Its run-level events are listed below.
          </p>
        ) : (
          <section aria-label="Execution steps" className={styles.steps}>
            <div className={styles.stepsHeader}>
              <ul className={styles.legend} aria-label="Steps by status">
                {statusCounts.map(({ status, count }) => (
                  <li key={status}>
                    <Badge tone={STEP_STATUS_DISPLAY[status].tone}>
                      {count} {STEP_STATUS_DISPLAY[status].label.toLowerCase()}
                    </Badge>
                  </li>
                ))}
              </ul>
              <div className={styles.expandActions}>
                <Button size="sm" variant="ghost" onClick={() => setAllExpanded(true)}>
                  Expand all
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setAllExpanded(false)}>
                  Collapse all
                </Button>
              </div>
            </div>
            <ol className={styles.stepList} aria-label="Steps in execution order">
              {model.steps.map((step) => (
                <JournalStepCard
                  key={step.key}
                  step={step}
                  isExpanded={isStepExpanded(step.key, step.status)}
                  onToggle={() =>
                    setExpansionByStep((previous) => ({
                      ...previous,
                      [step.key]: !isStepExpanded(step.key, step.status),
                    }))
                  }
                />
              ))}
            </ol>
          </section>
        )}

        {model.runEvents.length > 0 && (
          <details className={styles.runEvents}>
            <summary className={styles.runEventsSummary}>
              Run events <span className={styles.count}>{model.runEvents.length}</span>
            </summary>
            <div className={styles.runEventsBody}>
              <JournalEventList events={model.runEvents} />
            </div>
          </details>
        )}
      </div>
    );
  }

  return (
    <Modal
      size="lg"
      title="Run details"
      subtitle={<span className={styles.runId}>Run {run.id}</span>}
      closeLabel="Close run details"
      onClose={onClose}
      footerEnd={
        <>
          <Button onClick={onReload} isLoading={isLoading}>
            Refresh
          </Button>
          <Button variant="primary" onClick={onClose}>
            Close
          </Button>
        </>
      }
    >
      {renderBody()}
    </Modal>
  );
}

/**
 * What the run was asked: the prompt (collapsible, and clipped with "Show more" when long) and
 * the documents attached to it.
 */
function RunRequestSection({ request }: { request: RunRequest }) {
  return (
    <section aria-label="Run request" className={styles.output}>
      <details className={styles.request} open>
        <summary className={styles.requestSummary}>
          <Icon name="chevron-right" size="sm" className={styles.requestChevron} />
          <h3 className={styles.outputTitle}>Prompt</h3>
        </summary>
        <div className={styles.requestBody}>
          {request.prompt ? (
            <ValueBlock value={request.prompt} />
          ) : (
            <p className={styles.muted}>No prompt text was recorded.</p>
          )}
        </div>
      </details>
      {request.documents.length > 0 && (
        <div className={styles.outputText}>
          <span className={styles.outputLabel}>
            Attached documents ({request.documents.length})
          </span>
          <ul className={styles.fileList} aria-label="Attached documents">
            {request.documents.map((document) => (
              <li key={document.documentId} className={styles.file}>
                <Icon name="file" size="sm" className={styles.fileIcon} />
                <span className={styles.fileName}>{document.name}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

interface RunOutputSectionProps {
  output: RunOutput;
  isRunActive: boolean;
  /** Set when the run completed, so its output can be approved into Knowledge. */
  approvalRun: RunReference | null;
}

/**
 * What the run ended with: the last step's result as one piece, and any files created. The result
 * can be downloaded and saved to Knowledge, as on the AI Workspace.
 */
function RunOutputSection({ output, isRunActive, approvalRun }: RunOutputSectionProps) {
  const isEmpty = output.items.length === 0 && output.artifacts.length === 0;
  const preparedOutput = useMemo(
    () => prepareOutput(buildRunOutputText(output.items)),
    [output.items],
  );
  const printableRef = useRef<HTMLDivElement>(null);
  const download = useOutputDownload(preparedOutput, printableRef);

  return (
    <section aria-label="Run output" className={styles.output}>
      <div className={styles.outputHeader}>
        <h3 className={styles.outputTitle}>Run output</h3>
        <div className={styles.outputActions}>
          {output.items.length > 0 && approvalRun && (
            <ApproveToKnowledge run={approvalRun} placement="header" />
          )}
          {preparedOutput.text && <DownloadMenu {...download.menu} />}
        </div>
      </div>
      {download.errorMessage && (
        <p className={styles.downloadError} role="alert">
          {download.errorMessage}
        </p>
      )}
      {isEmpty ? (
        <p className={styles.muted}>
          {isRunActive
            ? "The run is still in progress. Its output appears once steps finish."
            : "No output was recorded for this run."}
        </p>
      ) : (
        <>
          {output.items.length > 0 && (
            <div ref={printableRef} className={styles.outputItems}>
              {output.items.map(({ label, text }, itemIndex) => (
                // Items of one step, in the agents' order, so position identifies them.
                <div key={itemIndex} className={styles.outputText}>
                  {output.items.length > 1 && <span className={styles.outputLabel}>{label}</span>}
                  <ValueBlock value={text} isFull />
                </div>
              ))}
            </div>
          )}
          {output.artifacts.length > 0 && (
            <div className={styles.outputText}>
              <span className={styles.outputLabel}>Files created</span>
              <ul className={styles.fileList}>
                {output.artifacts.map((artifact, artifactIndex) => (
                  <li key={`${artifact.artifactId}-${artifactIndex}`} className={styles.file}>
                    <span className={styles.runId}>{artifact.name || "Unnamed file"}</span>
                    {artifact.contentType && (
                      <span className={styles.muted}>{artifact.contentType}</span>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
    </section>
  );
}
