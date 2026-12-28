import type { QuestionAnswer } from "../../humanInput/runInputRequests";
import { QuestionText } from "../QuestionText/QuestionText";
import { Icon } from "../../../../components/Icon";
import type { PendingApproval, ToolCallDecision } from "../../approvals/runApprovals";
import type {
  HumanResponse,
  NamedApproval,
  NamedInputRequest,
} from "../../humanInput/humanResponses";
import {
  APPROVAL_FLAG,
  APPROVED_FOR_RUN_LABEL,
  describeApprovalRequest,
  describeAttachedDocuments,
  INPUT_FLAG,
} from "../../thread/workspaceCopy";
import { ApprovalRequestForm } from "../ApprovalRequestCard/ApprovalRequestCard";
import { describeAnswerState } from "../../humanInput/answerState";
import type { AnswerInProgress } from "../../store/aiWorkspaceSlice";
import { InputAnswerForm } from "../InputRequestCard/InputRequestCard";
import styles from "./RunActivity.module.scss";

/** What the run's agents are waiting on, and how to answer it. Only the live activity has these. */
export interface HumanRequestHandlers {
  approvals: readonly NamedApproval[];
  inputRequests: readonly NamedInputRequest[];
  onDecideApproval: (approval: PendingApproval, decision: ToolCallDecision) => Promise<void>;
  onSubmitAnswers: (answers: QuestionAnswer[]) => Promise<void>;
  /** An answer being sent: the questions can't be answered meanwhile. */
  answerInProgress: AnswerInProgress | null;
}

/** The decisions and answers a person gave one agent, as rows of its fields. */
export function HumanResponseFields({ responses }: { responses: readonly HumanResponse[] }) {
  return responses.map((response) =>
    response.kind === "approval" ? (
      <div key={response.id} className={styles.field}>
        <dt>Approval:</dt>
        <dd>
          <code>{response.toolName}</code>{" "}
          <span className={response.approved ? styles.approved : styles.rejected}>
            {response.approveAllForRun
              ? APPROVED_FOR_RUN_LABEL
              : response.approved
                ? "Approved"
                : "Rejected"}
          </span>
          {response.comment && <span className={styles.muted}> · {response.comment}</span>}
        </dd>
      </div>
    ) : (
      <div key={response.id} className={styles.field}>
        <dt>Your answer:</dt>
        <dd>
          {response.question && (
            <div className={styles.askedQuestion}>
              <QuestionText text={response.question} />
            </div>
          )}
          {response.selectedOptions.length > 0 && (
            <span className={styles.answer}>{response.selectedOptions.join("; ")}</span>
          )}
          {response.answer && <span className={styles.answer}>{response.answer}</span>}
          {response.documents.length > 0 && (
            <span className={styles.answer}>{describeAttachedDocuments(response.documents)}</span>
          )}
        </dd>
      </div>
    ),
  );
}

interface HumanRequestsProps {
  /** The agent the requests came from, as the activity names it. */
  agentName: string;
  approvals: readonly NamedApproval[];
  inputRequests: readonly NamedInputRequest[];
  handlers: HumanRequestHandlers;
}

/** An agent's open requests, right under it: each tool call to approve, then its questions. */
export function HumanRequests({
  agentName,
  approvals,
  inputRequests,
  handlers,
}: HumanRequestsProps) {
  return (
    <>
      {approvals.map((approval) => (
        <section
          key={approval.approvalId}
          className={styles.humanRequest}
          aria-label={`${agentName}: ${APPROVAL_FLAG}`}
        >
          <p className={styles.humanRequestFlag}>
            <Icon name="status-needs-input" size="xs" />
            {APPROVAL_FLAG}
          </p>
          <p className={styles.humanRequestText}>
            {describeApprovalRequest(agentName, approval.toolName)}
          </p>
          <ApprovalRequestForm approval={approval} onDecide={handlers.onDecideApproval} />
        </section>
      ))}
      {inputRequests.length > 0 && (
        <InputAnswerForm
          questions={inputRequests}
          onSubmitAnswers={handlers.onSubmitAnswers}
          {...describeAnswerState(
            handlers.answerInProgress,
            inputRequests.map((request) => request.inputId),
          )}
        >
          {(request, form) => (
            <section className={styles.humanRequest} aria-label={`${agentName}: ${INPUT_FLAG}`}>
              <p className={styles.humanRequestFlag}>
                <Icon name="status-needs-input" size="xs" />
                {INPUT_FLAG}
              </p>
              <p className={styles.questionIntro}>{agentName} needs this from you:</p>
              <div className={styles.question}>
                <QuestionText text={request.question} />
              </div>
              {request.context && <p className={styles.questionContext}>{request.context}</p>}
              {form}
            </section>
          )}
        </InputAnswerForm>
      )}
    </>
  );
}
