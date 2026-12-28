import { useId, useState } from "react";
import { Button } from "../../../../components/Button";
import { TextArea } from "../../../../components/TextArea";
import { toAppError } from "../../../../errors";
import type { ToolCallDecision, PendingApproval } from "../../approvals/runApprovals";
import { isStarterOnlyRefusal } from "../../services/accountRuns";
import type { AgentCardData } from "../../thread/threadTypes";
import {
  APPROVAL_ARGUMENTS_LABEL,
  APPROVAL_COMMENT_HINT,
  APPROVAL_COMMENT_LABEL,
  APPROVAL_FORBIDDEN_MESSAGE,
  APPROVAL_STARTER_ONLY_MESSAGE,
  APPROVE_ALL_HINT,
  APPROVE_ALL_LABEL,
  APPROVE_LABEL,
  REJECT_LABEL,
} from "../../thread/workspaceCopy";
import { AgentCard } from "../AgentCard/AgentCard";
import styles from "./ApprovalRequestCard.module.scss";

interface ApprovalRequestFormProps {
  approval: PendingApproval;
  /**
   * Sends the decision. It must reject when the backend did not accept it: the form then shows
   * why and keeps the comment, and the request stays open.
   */
  onDecide: (approval: PendingApproval, decision: ToolCallDecision) => Promise<void>;
}

type Choice = "approve" | "approve_all" | "reject";

/** A tool call's arguments, a comment, and Approve / Approve all for this run / Reject. */
export function ApprovalRequestForm({ approval, onDecide }: ApprovalRequestFormProps) {
  const [comment, setComment] = useState("");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState<Choice | null>(null);
  const argumentsId = useId();
  const commentId = useId();
  const hintId = useId();
  const errorId = useId();
  const approveAllHintId = useId();
  const starterOnlyId = useId();

  async function decide(choice: Choice) {
    setSubmitting(choice);
    setErrorMessage(null);
    try {
      await onDecide(approval, {
        approved: choice !== "reject",
        approveAllForRun: choice === "approve_all",
        comment,
      });
    } catch (thrownError) {
      const error = toAppError(thrownError);
      if (isStarterOnlyRefusal(error)) setErrorMessage(APPROVAL_STARTER_ONLY_MESSAGE);
      else {
        setErrorMessage(error.code === "FORBIDDEN" ? APPROVAL_FORBIDDEN_MESSAGE : error.message);
      }
      setSubmitting(null);
    }
  }

  return (
    <div className={styles.request} data-approval-request>
      <p id={argumentsId} className={styles.label}>
        {APPROVAL_ARGUMENTS_LABEL}
      </p>
      <pre className={styles.arguments} aria-labelledby={argumentsId}>
        {approval.arguments || "None"}
      </pre>
      <label htmlFor={commentId} className={styles.label}>
        {APPROVAL_COMMENT_LABEL}
      </label>
      <TextArea
        id={commentId}
        className={styles.comment}
        rows={2}
        aria-describedby={errorMessage ? `${hintId} ${errorId}` : hintId}
        value={comment}
        disabled={submitting !== null}
        onChange={(event) => setComment(event.target.value)}
      />
      <span id={hintId} className={styles.hint}>
        {APPROVAL_COMMENT_HINT}
      </span>
      {errorMessage && (
        <p id={errorId} className={styles.error} role="alert">
          {errorMessage}
        </p>
      )}
      {approval.isStarterOnly && (
        <p id={starterOnlyId} className={styles.restriction}>
          {APPROVAL_STARTER_ONLY_MESSAGE}
        </p>
      )}
      <div className={styles.actions}>
        <Button
          variant="primary"
          leadingIcon="check"
          aria-describedby={approval.isStarterOnly ? starterOnlyId : undefined}
          isLoading={submitting === "approve"}
          disabled={approval.isStarterOnly || (submitting !== null && submitting !== "approve")}
          onClick={() => void decide("approve")}
        >
          {APPROVE_LABEL}
        </Button>
        <Button
          variant="secondary"
          leadingIcon="check"
          aria-describedby={approval.isStarterOnly ? starterOnlyId : approveAllHintId}
          isLoading={submitting === "approve_all"}
          disabled={approval.isStarterOnly || (submitting !== null && submitting !== "approve_all")}
          onClick={() => void decide("approve_all")}
        >
          {APPROVE_ALL_LABEL}
        </Button>
        <Button
          variant="danger"
          isLoading={submitting === "reject"}
          disabled={submitting !== null && submitting !== "reject"}
          onClick={() => void decide("reject")}
        >
          {REJECT_LABEL}
        </Button>
      </div>
      <span id={approveAllHintId} className={styles.hint}>
        {APPROVE_ALL_HINT}
      </span>
    </div>
  );
}

interface ApprovalRequestCardProps extends ApprovalRequestFormProps {
  card: AgentCardData;
}

/**
 * A tool call an agent wants to make, as a message of the conversation. Used when the run's live
 * activity isn't shown; otherwise the request sits with its agent there.
 */
export function ApprovalRequestCard({ card, approval, onDecide }: ApprovalRequestCardProps) {
  return (
    <AgentCard card={card}>
      <ApprovalRequestForm approval={approval} onDecide={onDecide} />
    </AgentCard>
  );
}
