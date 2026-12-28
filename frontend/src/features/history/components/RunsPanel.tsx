import { AuthorizedAction, requireAction } from "../../../authorization";
import { Badge } from "../../../components/Badge";
import { Button } from "../../../components/Button";
import { DataTable, type DataTableColumn } from "../../../components/DataTable";
import { Panel } from "../../../components/Panel";
import { StatusMessage } from "../../../components/StatusMessage";
import { formatDateTime } from "../../../utils/formatters";
import { joinClassNames } from "../../../utils/joinClassNames";
import { describeAccountFailure } from "../../aiWorkspace/services/accountRuns";
import { describeNotResumable } from "../../aiWorkspace/services/runResume";
import {
  formatElapsed,
  getRunStatusDisplay,
  isActiveRunStatus,
  isStoppedRunStatus,
} from "../historyLabels";
import { resolveUserName, type UserNames } from "../api/historyApi";
import type { WorkflowRun } from "../types";
import { HistorySkeleton } from "./HistorySkeleton";
import styles from "./RunsPanel.module.scss";

interface RunsPanelProps {
  workflowName: string;
  runs: readonly WorkflowRun[];
  selectedRunId: string | null;
  userNames: UserNames;
  isLoading: boolean;
  errorMessage: string | null;
  /** Runs whose resume request is in flight; their Resume button shows as busy and is disabled. */
  resumingRunIds: ReadonlySet<string>;
  /** Why the last resume request did not go through, in words for people; null when none failed. */
  resumeFailureMessage: string | null;
  onSelectRun: (runId: string) => void;
  onResumeRun: (runId: string) => void;
  onReload: () => void;
  /** The last page read was full, so older runs may follow. */
  hasOlderRuns: boolean;
  isLoadingOlderRuns: boolean;
  /** Why the older runs couldn't be read; null when they could. */
  olderRunsErrorMessage: string | null;
  onLoadOlderRuns: () => void;
}

/** Runs of the selected workflow, newest first; choosing one opens its journal. */
export function RunsPanel({
  workflowName,
  runs,
  selectedRunId,
  userNames,
  isLoading,
  errorMessage,
  resumingRunIds,
  resumeFailureMessage,
  onSelectRun,
  onResumeRun,
  onReload,
  hasOlderRuns,
  isLoadingOlderRuns,
  olderRunsErrorMessage,
  onLoadOlderRuns,
}: RunsPanelProps) {
  const columns: DataTableColumn<WorkflowRun>[] = [
    {
      id: "status",
      header: "Status",
      className: styles.statusColumn,
      renderCell: (run) => {
        const statusDisplay = getRunStatusDisplay(run.status);
        return (
          <div className={styles.statusCell}>
            <Badge tone={statusDisplay.tone}>{statusDisplay.label}</Badge>
            {isActiveRunStatus(run.status) && run.currentStep && (
              <span className={styles.secondary}>Step {run.currentStep}</span>
            )}
            {isStoppedRunStatus(run.status) && run.failureCode && (
              <span className={joinClassNames(styles.secondary, styles.truncate)}>
                Error: <code title={run.failureCode}>{run.failureCode}</code>
              </span>
            )}
            {isStoppedRunStatus(run.status) && describeAccountFailure(run.failureCode) && (
              <span className={styles.secondary}>{describeAccountFailure(run.failureCode)}</span>
            )}
            {isStoppedRunStatus(run.status) && !run.canResume && run.resumeReason && (
              <span className={styles.secondary}>{describeNotResumable(run.resumeReason)}</span>
            )}
          </div>
        );
      },
    },
    {
      id: "started",
      header: "Started",
      className: styles.startedColumn,
      renderCell: (run) => formatDateTime(run.createdAt),
    },
    {
      id: "duration",
      header: "Duration",
      className: styles.durationColumn,
      renderCell: (run) =>
        isActiveRunStatus(run.status) && !run.durationSeconds
          ? "In progress"
          : formatElapsed(run.durationSeconds),
    },
    {
      id: "runBy",
      header: "Run by",
      renderCell: (run) => (
        <div className={styles.statusCell}>
          <span className={styles.truncate} title={run.runBy || undefined}>
            {run.runBy || run.runByName ? resolveUserName(run, userNames) : "—"}
          </span>
          {run.agent && (
            <span className={joinClassNames(styles.secondary, styles.truncate)}>{run.agent}</span>
          )}
        </div>
      ),
    },
    {
      id: "action",
      header: "Action",
      className: styles.actionColumn,
      renderCell: (run) => {
        const isSelected = run.id === selectedRunId;
        const isResuming = resumingRunIds.has(run.id);
        // The button is stretched over its row, so the whole row opens the run's journal.
        return (
          <div className={styles.actionCell}>
            <Button
              size="sm"
              variant={isSelected ? "primary" : "secondary"}
              className={styles.viewButton}
              aria-pressed={isSelected}
              aria-label={`View journal for run ${run.id}`}
              title={run.id}
              onClick={() => onSelectRun(run.id)}
            >
              {isSelected ? "Viewing" : "View details"}
            </Button>
            {run.canResume && (
              // Continues this run from the step it stopped at. Resuming is part of running:
              // disabled, with a reason, only for someone without the `run.start` permission.
              <AuthorizedAction requirement={requireAction("run.start")}>
                {(access) => (
                  <Button
                    size="sm"
                    leadingIcon="play"
                    className={styles.resumeButton}
                    {...access}
                    // One run is resumed at a time: the others wait until it has been handed over.
                    disabled={access.disabled || (resumingRunIds.size > 0 && !isResuming)}
                    isLoading={isResuming}
                    aria-label={`Resume run ${run.id}`}
                    onClick={() => onResumeRun(run.id)}
                  >
                    Resume
                  </Button>
                )}
              </AuthorizedAction>
            )}
          </div>
        );
      },
    },
  ];

  function renderBody() {
    if (isLoading) return <HistorySkeleton label="Loading runs" rows={4} />;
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
    return (
      <>
        {resumeFailureMessage && (
          <div className={styles.notice}>
            <StatusMessage tone="error" message={resumeFailureMessage} />
          </div>
        )}
        <DataTable
          caption={`Runs of ${workflowName}`}
          columns={columns}
          rows={runs}
          getRowKey={(run) => run.id}
          rowClassName={(run) =>
            joinClassNames(styles.row, run.id === selectedRunId && styles.selectedRow)
          }
          isLoading={false}
          loadingMessage="Loading runs"
          emptyMessage="This workflow has not been run yet."
          isEmbedded
        />
        {olderRunsErrorMessage && (
          <div className={styles.notice}>
            <StatusMessage
              tone="error"
              message={olderRunsErrorMessage}
              retryLabel="Try again"
              onRetry={onLoadOlderRuns}
            />
          </div>
        )}
        {hasOlderRuns && !olderRunsErrorMessage && (
          <div className={styles.loadOlder}>
            <Button
              size="sm"
              variant="secondary"
              isLoading={isLoadingOlderRuns}
              onClick={onLoadOlderRuns}
            >
              Load older runs
            </Button>
          </div>
        )}
      </>
    );
  }

  return (
    <Panel
      title="Runs"
      subtitle={workflowName}
      bodySpacing="flush"
      headerActions={
        <Button size="sm" onClick={onReload} isLoading={isLoading}>
          Refresh
        </Button>
      }
    >
      {renderBody()}
    </Panel>
  );
}
