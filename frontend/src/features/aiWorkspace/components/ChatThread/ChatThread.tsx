import type { QuestionAnswer } from "../../humanInput/runInputRequests";
import { AuthorizedAction, requireAction } from "../../../../authorization";
import { Button } from "../../../../components/Button";
import type { RequirementRecord, RequirementsResult } from "../../results/requirementsResult";
import { findQuickActionForIntent } from "../../quickActions";
import { getArtifactFileName } from "../../services/artifactDownload";
import type {
  AgentCardData,
  AssistantMessage,
  ExecutionMeta,
  ThreadItem,
} from "../../thread/threadTypes";
import { ASSISTANT_NAME } from "../../thread/workspaceCopy";
import type { ArtifactSummary, RunReference, SubmitPayload, WorkflowIntent } from "../../types";
import type { ToolCallDecision, PendingApproval } from "../../approvals/runApprovals";
import { AgentCard } from "../AgentCard/AgentCard";
import { ApprovalRequestCard } from "../ApprovalRequestCard/ApprovalRequestCard";
import { ExecutionCard } from "../ExecutionCard/ExecutionCard";
import { ExecutionSummary } from "../ExecutionSummary/ExecutionSummary";
import { ExecutionFooter } from "../ExecutionFooter/ExecutionFooter";
import { GeneratedDocuments } from "../GeneratedDocuments/GeneratedDocuments";
import { DocumentProgressCard } from "../DocumentProgressCard/DocumentProgressCard";
import { InputRequestCard } from "../InputRequestCard/InputRequestCard";
import type { AnswerInProgress } from "../../store/aiWorkspaceSlice";
import { RequirementsResultCard } from "../RequirementsResultCard/RequirementsResultCard";
import { ThreadLine } from "../ThreadLine/ThreadLine";
import { UserBubble } from "../UserBubble/UserBubble";
import styles from "./ChatThread.module.scss";

export interface ChatThreadHandlers {
  onSelectIntent: (intent: WorkflowIntent) => void;
  onRetrySubmit: (payload: SubmitPayload) => void;
  onResumeRun: (run: RunReference) => void;
  onDownloadArtifact: (run: RunReference, artifact: ArtifactSummary) => void;
  /**
   * Delivers answers to the agents that asked (`inputId` null answers the oldest open question);
   * rejects when the backend does not accept them.
   */
  onSubmitAnswers: (answers: QuestionAnswer[]) => Promise<void>;
  /** An answer being sent: questions show its documents' progress and are locked meanwhile. */
  answerInProgress: AnswerInProgress | null;
  /** Sends a decision on a tool call the run paused for; rejects when the backend refuses it. */
  onDecideApproval: (approval: PendingApproval, decision: ToolCallDecision) => Promise<void>;
  onEditRequirement: (requirement: RequirementRecord) => void;
  onDownloadCsv: (result: RequirementsResult) => void;
  onViewHistory: () => void;
  /** Opens the journal of one step of the run on screen. */
  onViewLogs: (stepId: string) => void;
  /** Asks to cancel the run on screen (the page confirms first). */
  onCancelExecution: () => void;
}

interface ChatThreadProps extends ChatThreadHandlers {
  items: readonly ThreadItem[];
  isBusy: boolean;
}

/** What assistive tech should hear about the latest change, without re-reading the whole thread. */
function describeLatestItem(items: readonly ThreadItem[]): string {
  const latestItem = items.at(-1);
  switch (latestItem?.kind) {
    case "agent":
    case "input_request":
    case "approval_request":
      return latestItem.card.paragraphs.join(" ");
    case "event":
    case "working":
      return latestItem.text;
    case "execution":
      return `${latestItem.run.workflowName} ${latestItem.run.phase.replace("_", " ")}`;
    case "outcome":
      return latestItem.message.text;
    case "result":
      return latestItem.result.title;
    default:
      return "";
  }
}

interface OutcomeMessageProps extends ChatThreadHandlers {
  message: AssistantMessage;
  /** The run behind a workflow result, for the footer under its documents. */
  execution: ExecutionMeta | null;
  isBusy: boolean;
}

/** The workflow's outcome: its text, and what can be done with it (retry, resume, files, next tasks). */
function OutcomeMessage({
  message,
  execution,
  isBusy,
  onSelectIntent,
  onRetrySubmit,
  onResumeRun,
  onDownloadArtifact,
}: OutcomeMessageProps) {
  const isWorkflowResult = message.isWorkflowOutput === true;

  if (isWorkflowResult) {
    // A run's result: its generated documents as cards, the run's footer, and what to do next.
    return (
      <div className={styles.result}>
        <GeneratedDocuments
          output={{
            text: message.text,
            run: message.outputRun ?? null,
            defaultTitle: "",
          }}
          files={message.generatedFiles ?? null}
          onDownloadArtifact={onDownloadArtifact}
        />
        {execution && <ExecutionFooter execution={execution} copyText={message.text} />}
        {message.suggestedIntents.length > 0 && (
          <ul className={styles.choices} aria-label="Suggested tasks">
            {message.suggestedIntents.map((intent) => (
              <li key={intent}>
                <Button size="sm" disabled={isBusy} onClick={() => onSelectIntent(intent)}>
                  {findQuickActionForIntent(intent).label}
                </Button>
              </li>
            ))}
          </ul>
        )}
      </div>
    );
  }

  // A notice or an error stays a plain message.
  const card: AgentCardData = {
    label: ASSISTANT_NAME,
    tone: message.tone === "error" ? "error" : "default",
    paragraphs: [message.text],
  };
  const { retryPayload, resume, generatedFiles } = message;

  return (
    <AgentCard card={card}>
      {(retryPayload || resume) && (
        <div className={styles.actions}>
          {retryPayload && (
            <Button
              size="sm"
              leadingIcon="undo"
              disabled={isBusy}
              onClick={() => onRetrySubmit(retryPayload)}
            >
              Try again
            </Button>
          )}
          {resume && (
            // Resuming is part of running: whoever may start runs in the project may resume them.
            // Disabled, with a reason, for a person without the project's `run.start` permission.
            <AuthorizedAction requirement={requireAction("run.start")}>
              {(access) => (
                <Button
                  size="sm"
                  leadingIcon="play"
                  {...access}
                  disabled={isBusy || access.disabled}
                  onClick={() => onResumeRun(resume)}
                >
                  Resume
                </Button>
              )}
            </AuthorizedAction>
          )}
        </div>
      )}
      {generatedFiles && (
        <ul className={styles.choices} aria-label="Generated files">
          {generatedFiles.files.map((file) => (
            <li key={file.id}>
              <Button
                size="sm"
                leadingIcon="file"
                onClick={() => onDownloadArtifact(generatedFiles.run, file)}
              >
                {`Download ${getArtifactFileName(file)}${file.partial ? " (partial)" : ""}`}
              </Button>
            </li>
          ))}
        </ul>
      )}
      {message.suggestedIntents.length > 0 && (
        <ul className={styles.choices} aria-label="Suggested tasks">
          {message.suggestedIntents.map((intent) => (
            <li key={intent}>
              <Button size="sm" disabled={isBusy} onClick={() => onSelectIntent(intent)}>
                {findQuickActionForIntent(intent).label}
              </Button>
            </li>
          ))}
        </ul>
      )}
    </AgentCard>
  );
}

type QuestionItem = Extract<ThreadItem, { kind: "input_request" }>;

/** The thread as it is shown: questions that follow each other are answered in one form. */
type ShownItem =
  Exclude<ThreadItem, QuestionItem> | { kind: "questions"; id: string; requests: QuestionItem[] };

function groupQuestions(items: readonly ThreadItem[]): ShownItem[] {
  const shown: ShownItem[] = [];
  let groups = 0;
  for (const item of items) {
    const last = shown.at(-1);
    if (item.kind !== "input_request") shown.push(item);
    else if (last?.kind === "questions") last.requests.push(item);
    // The id doesn't depend on a question: the form stays while questions are closed or added.
    else shown.push({ kind: "questions", id: `questions-${(groups += 1)}`, requests: [item] });
  }
  return shown;
}

/** The conversation as a flowing document: messages, run activity, questions and results. */
export function ChatThread({ items, isBusy, ...handlers }: ChatThreadProps) {
  return (
    <div className={styles.thread}>
      <p className={styles.announcement} role="status">
        {describeLatestItem(items)}
      </p>
      <div className={styles.items} role="log" aria-label="Conversation" aria-live="off">
        {groupQuestions(items).map((item) => {
          switch (item.kind) {
            case "user":
              return <UserBubble key={item.id} text={item.text} fileNames={item.fileNames} />;
            case "agent":
              return <AgentCard key={item.id} card={item.card} />;
            case "event":
              return <ThreadLine key={item.id} variant="event" text={item.text} />;
            case "working":
              return <ThreadLine key={item.id} variant="working" text={item.text} />;
            case "questions":
              return (
                <InputRequestCard
                  key={item.id}
                  requests={item.requests}
                  onSubmitAnswers={handlers.onSubmitAnswers}
                  answerInProgress={handlers.answerInProgress}
                />
              );
            case "documents":
              return <DocumentProgressCard key={item.id} documents={item.documents} />;
            case "approval_request":
              return (
                <ApprovalRequestCard
                  key={item.id}
                  card={item.card}
                  approval={item.approval}
                  onDecide={handlers.onDecideApproval}
                />
              );
            case "outcome":
              return (
                <OutcomeMessage
                  key={item.id}
                  message={item.message}
                  execution={item.execution}
                  isBusy={isBusy}
                  {...handlers}
                />
              );
            case "execution":
              return (
                <ExecutionCard
                  key={item.id}
                  run={item.run}
                  events={item.events}
                  request={item.request}
                  responses={item.responses}
                  onViewLogs={item.isActive ? handlers.onViewLogs : undefined}
                  onCancel={item.isActive ? handlers.onCancelExecution : undefined}
                />
              );
            case "execution_summary":
              return <ExecutionSummary key={item.id} runId={item.runId} />;
            case "result":
              return (
                <RequirementsResultCard
                  key={item.id}
                  result={item.result}
                  onEditRequirement={handlers.onEditRequirement}
                  onDownloadCsv={() => handlers.onDownloadCsv(item.result)}
                  onViewHistory={handlers.onViewHistory}
                />
              );
          }
        })}
      </div>
    </div>
  );
}
