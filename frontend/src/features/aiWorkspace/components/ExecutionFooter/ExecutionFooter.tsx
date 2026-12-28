import { useState } from "react";
import { ROUTE_PATHS } from "../../../../router/routePaths";
import { Icon } from "../../../../components/Icon";
import { TextLink } from "../../../../components/TextLink";
import { joinClassNames } from "../../../../utils/joinClassNames";
import { useCopyToClipboard } from "../../hooks/useCopyToClipboard";
import { formatCompactTokens } from "../../runView/executionDetails";
import type { ExecutionMeta } from "../../thread/threadTypes";
import styles from "./ExecutionFooter.module.scss";

interface ExecutionFooterProps {
  execution: ExecutionMeta;
  /** The text the copy action puts on the clipboard: the run's output. */
  copyText: string;
}

type Feedback = "up" | "down" | null;

function describeTokens(execution: ExecutionMeta): string {
  const { totalTokens, tokenLimit } = execution;
  if (totalTokens === null) return "";
  const used = formatCompactTokens(totalTokens);
  return tokenLimit !== null
    ? `${used} of ${formatCompactTokens(tokenLimit)} token limit`
    : `${used} tokens`;
}

const THUMB_PATH =
  "M7 22V11M2 13v7a2 2 0 0 0 2 2h12.4a2 2 0 0 0 2-1.7l1.4-9A2 2 0 0 0 17.8 9H14V5a3 3 0 0 0-3-3l-4 9";

function Thumb({ isDown }: { isDown?: boolean }) {
  return (
    <svg
      viewBox="0 0 24 24"
      width="16"
      height="16"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={isDown ? styles.flipped : undefined}
    >
      <path d={THUMB_PATH} />
    </svg>
  );
}

/**
 * Under a run's documents: copy, thumbs up/down, and what the run was (workflow and version,
 * tokens used against the limit, a link to its record). Only what the run reported is shown.
 */
export function ExecutionFooter({ execution, copyText }: ExecutionFooterProps) {
  const { status, copy } = useCopyToClipboard();
  const [feedback, setFeedback] = useState<Feedback>(null);
  const meta = [
    `Workflow${execution.workflowName ? ` ${execution.workflowName}` : ""}${
      execution.workflowVersion ? ` v${execution.workflowVersion}` : ""
    }`,
    describeTokens(execution),
  ].filter(Boolean);

  return (
    <div className={styles.footer}>
      <div className={styles.actions} role="group" aria-label="Response actions">
        <button
          type="button"
          className={styles.action}
          aria-label={status === "copied" ? "Copied" : "Copy output"}
          onClick={() => void copy(copyText)}
        >
          <Icon name={status === "copied" ? "check" : "copy"} size="md" />
        </button>
        <button
          type="button"
          className={joinClassNames(styles.action, feedback === "up" && styles.active)}
          aria-label="Good response"
          aria-pressed={feedback === "up"}
          onClick={() => setFeedback(feedback === "up" ? null : "up")}
        >
          <Thumb />
        </button>
        <button
          type="button"
          className={joinClassNames(styles.action, feedback === "down" && styles.active)}
          aria-label="Bad response"
          aria-pressed={feedback === "down"}
          onClick={() => setFeedback(feedback === "down" ? null : "down")}
        >
          <Thumb isDown />
        </button>
      </div>
      <p className={styles.meta}>
        {meta.join(" · ")}
        {meta.length > 0 && " · "}
        <TextLink to={ROUTE_PATHS.history} label="View this run in History">
          trace in History
        </TextLink>
      </p>
    </div>
  );
}
