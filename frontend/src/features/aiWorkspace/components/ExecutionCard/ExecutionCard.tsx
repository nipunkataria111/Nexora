import { useId, useMemo, useState } from "react";
import { Badge, type BadgeTone } from "../../../../components/Badge";
import { Button } from "../../../../components/Button";
import { Icon } from "../../../../components/Icon";
import { StatusMessage } from "../../../../components/StatusMessage";
import { joinClassNames } from "../../../../utils/joinClassNames";
import type { HumanResponse } from "../../humanInput/humanResponses";
import type { ActivityEvent, TokenUsage } from "../../liveActivity/runActivity";
import {
  deriveExecutionDetails,
  formatCompactTokens,
  type ExecutionDetails,
  type ExecutionRow,
} from "../../runView/executionDetails";
import {
  formatStepDuration,
  RUN_PHASE_DISPLAY,
  STEP_STATUS_LABEL,
} from "../../runView/runViewDisplay";
import type { RunStepStatus, RunView } from "../../runView/runViewTypes";
import { RunActivity } from "../RunActivity/RunActivity";
import { RunStatusIcon } from "../RunStatusIcon/RunStatusIcon";
import styles from "./ExecutionCard.module.scss";

interface ExecutionCardProps {
  run: RunView;
  events: readonly ActivityEvent[];
  request: string;
  responses: readonly HumanResponse[];
  /** Opens a started step's logs; absent for a run that is not on screen. */
  onViewLogs?: (stepId: string) => void;
  /** Cancels the run (while it can still be cancelled); absent for a run that is not on screen. */
  onCancel?: () => void;
}

const STEP_TONE: Record<RunStepStatus, BadgeTone> = {
  queued: "neutral",
  running: "info",
  needs_input: "warning",
  completed: "success",
  failed: "danger",
  cancelled: "neutral",
  interrupted: "warning",
};

function isOver(run: RunView): boolean {
  return run.phase === "completed" || run.phase === "failed" || run.phase === "cancelled";
}

function describeStepStatus(row: ExecutionRow): string {
  if (row.isRetrying) return "Retrying";
  // A step that has not started is pending, not "queued", in the conversation.
  return row.status === "queued" ? "Pending" : STEP_STATUS_LABEL[row.status];
}

function describeUsage(usage: TokenUsage | null): string {
  return usage?.totalTokens != null ? `${formatCompactTokens(usage.totalTokens)} tok` : "";
}

/** "Completed · 6 of 6 steps · 23k tokens": the card's one-line summary. */
function describeSummaryLine(run: RunView, details: ExecutionDetails): string {
  const parts = [RUN_PHASE_DISPLAY[run.phase].label];
  if (details.totalSteps > 0)
    parts.push(`${details.completedSteps} of ${details.totalSteps} steps`);
  if (details.totalTokens !== null) {
    parts.push(`${formatCompactTokens(details.totalTokens)} tokens`);
  }
  return parts.join(" · ");
}

function describeHeading(run: RunView): string {
  const parts = [run.workflowName || "Workflow"];
  if (run.workflowVersion) parts.push(`v${run.workflowVersion}`);
  return parts.join(" · ");
}

function StepRow({
  row,
  onViewLogs,
}: {
  row: ExecutionRow;
  onViewLogs?: (stepId: string) => void;
}) {
  const metrics = [
    describeUsage(row.usage),
    row.durationMs !== null && row.status !== "queued" ? formatStepDuration(row.durationMs) : "",
  ].filter(Boolean);
  return (
    <li className={styles.step}>
      <span className={styles.marker}>
        <RunStatusIcon status={row.status} size="sm" />
      </span>
      <div className={styles.stepBody}>
        <p className={styles.stepTitle}>
          <strong>{row.name}</strong>
          {row.description && <span className={styles.stepTask}> {row.description}</span>}
        </p>
        <div className={styles.stepMeta}>
          {row.model && <code className={styles.model}>{row.model}</code>}
          <Badge tone={STEP_TONE[row.status]}>{describeStepStatus(row)}</Badge>
          {metrics.length > 0 && <span className={styles.metrics}>{metrics.join(" · ")}</span>}
        </div>
        {row.detail && <p className={styles.problem}>{row.detail}</p>}
        {onViewLogs && row.status !== "queued" && (
          <button
            type="button"
            className={styles.logs}
            aria-label={`View logs for ${row.name}${row.description ? `: ${row.description}` : ""}`}
            onClick={() => onViewLogs(row.id)}
          >
            View logs
          </button>
        )}
        {row.limitations.map((limitation) => (
          <p key={limitation} className={styles.limitation}>
            {limitation}
          </p>
        ))}
      </div>
    </li>
  );
}

/**
 * A workflow run inside the conversation: a one-line summary that opens into every step, in
 * order, with its status, model and usage. It follows the run as its events arrive. While the run
 * works it is open; once it is over it closes by itself, unless the person chose how it shows.
 */
export function ExecutionCard({
  run,
  events,
  request,
  responses,
  onViewLogs,
  onCancel,
}: ExecutionCardProps) {
  const bodyId = useId();
  const details = useMemo(() => deriveExecutionDetails(run, events), [run, events]);
  // The person's own choice wins, while the run works and after it ends.
  const [chosenOpen, setChosenOpen] = useState<boolean | null>(null);
  const isOpen = chosenOpen ?? !isOver(run);
  const phase = RUN_PHASE_DISPLAY[run.phase];
  // A run can be cancelled once the backend has accepted it and until it has stopped.
  const canCancel = onCancel !== undefined && run.phase !== "starting" && !isOver(run);
  const hasProblem = run.phase === "failed" || run.phase === "interrupted";

  return (
    <section
      className={styles.execution}
      aria-label={`${run.workflowName || "Workflow"} execution`}
    >
      <p className={styles.heading}>
        <Icon name="arrow-forward" size="xs" />
        <strong>{describeHeading(run)}</strong>
      </p>
      <div className={joinClassNames(styles.card, hasProblem && styles.problemCard)}>
        <button
          type="button"
          className={styles.summary}
          aria-expanded={isOpen}
          aria-controls={bodyId}
          onClick={() => setChosenOpen(!isOpen)}
        >
          <span className={styles.status}>
            <Badge tone={phase.tone}>{phase.label}</Badge>
          </span>
          <span className={styles.summaryText}>{describeSummaryLine(run, details)}</span>
          <span className={styles.toggle}>{isOpen ? "Hide" : "Show details"}</span>
        </button>

        <div id={bodyId} className={styles.body} hidden={!isOpen}>
          {run.stepsSource === "loading" && (
            <StatusMessage tone="loading" message="Loading workflow steps…" />
          )}
          {run.stepsSource === "unavailable" && (
            <p className={styles.note} role="status">
              The workflow's steps could not be loaded. Showing what the run reports.
            </p>
          )}
          {details.rows.length > 0 && (
            <ol className={styles.steps} aria-label="Workflow steps">
              {details.rows.map((row, rowIndex) => (
                // Steps keep their order for the whole run; a step may have no id of its own.
                <StepRow key={`${rowIndex}-${row.id}`} row={row} onViewLogs={onViewLogs} />
              ))}
            </ol>
          )}
          {canCancel && (
            <div className={styles.cancel}>
              <Button variant="danger" size="sm" disabled={run.isCancelling} onClick={onCancel}>
                {run.isCancelling ? "Cancelling…" : "Cancel execution"}
              </Button>
            </div>
          )}
          {events.length > 0 && (
            <details className={styles.activity}>
              <summary>Agent activity</summary>
              <RunActivity
                events={events}
                live={!isOver(run)}
                request={request}
                responses={responses}
              />
            </details>
          )}
        </div>
      </div>
    </section>
  );
}
