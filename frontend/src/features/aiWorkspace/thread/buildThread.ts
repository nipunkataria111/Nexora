import type { HumanResponse } from "../humanInput/humanResponses";
import type { ActivityEvent } from "../liveActivity/runActivity";
import { parseRequirementsResult } from "../results/requirementsResult";
import { deriveExecutionDetails } from "../runView/executionDetails";
import { getStepDisplayName } from "../runView/runViewDisplay";
import type { RunView } from "../runView/runViewTypes";
import type { PendingApproval } from "../approvals/runApprovals";
import type { PendingInputRequest } from "../humanInput/runInputRequests";
import type { NamedApproval, NamedInputRequest } from "../humanInput/humanResponses";
import type { ConversationMessage } from "../types";
import type { ThreadItem } from "./threadTypes";
import {
  APPROVAL_FLAG,
  ASSISTANT_NAME,
  describeApprovalRequest,
  describeResumingAfterApproval,
  describeResumingAfterInput,
  describeWaitingForRequest,
  WAITING_REQUEST_NOTE,
} from "./workspaceCopy";

export interface BuildThreadInput {
  messages: readonly ConversationMessage[];
  runViewsById: Readonly<Record<string, RunView>>;
  activeRunId: string | null;
  /** The streamed activity of the run on screen, while it executes. */
  liveActivity?: RunActivityRecord | null;
  /** A request sent but not yet accepted as a run: shown as its card, after the latest message. */
  pendingRunView?: RunView | null;
}

/** The agent that asked, by name: from the workflow's agents, else the waiting step's name. */
function nameAgent(view: RunView, agentId: string, fallback: string): string {
  const agent = view.steps
    .flatMap((step) => step.agents)
    .find((stepAgent) => stepAgent.id === agentId);
  return agent?.name || fallback;
}

function buildApprovalRequest(
  view: RunView,
  approval: PendingApproval,
  fallbackName: string,
): ThreadItem {
  const agentName = nameAgent(view, approval.agentId, fallbackName);
  return {
    kind: "approval_request",
    id: `${view.runId}-approval-${approval.approvalId}`,
    card: {
      label: agentName,
      needsInput: true,
      flagLabel: APPROVAL_FLAG,
      paragraphs: [describeApprovalRequest(agentName, approval.toolName)],
    },
    approval,
  };
}

function buildInputRequest(
  view: RunView,
  request: PendingInputRequest,
  fallbackName: string,
): ThreadItem {
  return {
    kind: "input_request",
    id: `${view.runId}-input-${request.inputId}`,
    inputId: request.inputId,
    card: {
      label: nameAgent(view, request.agentId, fallbackName),
      needsInput: true,
      isQuestion: true,
      paragraphs: request.question.split("\n").filter((line) => line.trim()),
      note: request.context || undefined,
    },
    form: {
      options: request.options,
      allowsMultiple: request.allowsMultiple,
      maxSelections: request.maxSelections,
      allowsText: request.allowsText,
    },
  };
}

/** Who the run is waiting at: the current step's agent, else the assistant. */
function nameWaitingStep(view: RunView): string {
  return view.currentStep ? getStepDisplayName(view.currentStep) : ASSISTANT_NAME;
}

/** The run's open approvals and questions, each with the name of the agent that asked. */
export function listOpenRequests(view: RunView): {
  approvals: NamedApproval[];
  inputRequests: NamedInputRequest[];
} {
  if (view.phase !== "needs_input") return { approvals: [], inputRequests: [] };
  const waitingName = nameWaitingStep(view);
  return {
    approvals: view.approvals.pending.map((approval) => ({
      ...approval,
      agentName: nameAgent(view, approval.agentId, waitingName),
    })),
    inputRequests: view.inputs.pending.map((request) => ({
      ...request,
      agentName: nameAgent(view, request.agentId, waitingName),
    })),
  };
}

/**
 * A run waiting on a person: the tool calls to approve and the questions to answer (only on the
 * run on screen); once they are dealt with,
 * that the backend is continuing it; and before the request has been read, that it is waiting.
 */
function buildWaitingItems(view: RunView, isActiveRun: boolean): ThreadItem[] {
  const { approvals, inputs } = view;
  const waitingName = nameWaitingStep(view);
  if (approvals.pending.length > 0 || inputs.pending.length > 0) {
    if (!isActiveRun) return [];
    return [
      ...approvals.pending.map((approval) => buildApprovalRequest(view, approval, waitingName)),
      ...inputs.pending.map((request) => buildInputRequest(view, request, waitingName)),
    ];
  }
  if (approvals.hasDecided || inputs.hasAnswered) {
    return [
      {
        kind: "working",
        id: `${view.runId}-resuming`,
        text: inputs.hasAnswered
          ? describeResumingAfterInput(waitingName)
          : describeResumingAfterApproval(waitingName),
      },
    ];
  }
  return [
    {
      kind: "agent",
      id: `${view.runId}-waiting`,
      card: {
        label: waitingName,
        needsInput: true,
        paragraphs: [describeWaitingForRequest(waitingName), WAITING_REQUEST_NOTE],
      },
    },
  ];
}

/** The activity a run is shown with: what was streamed, and the decisions made along the way. */
export interface RunActivityRecord {
  events: readonly ActivityEvent[];
  responses: readonly HumanResponse[];
  /** What the event source is doing while it has nothing to show. */
  note: string | null;
}

const NO_ACTIVITY: RunActivityRecord = { events: [], responses: [], note: null };

const TERMINAL_PHASES: ReadonlySet<RunView["phase"]> = new Set([
  "completed",
  "failed",
  "cancelled",
  "interrupted",
]);

/**
 * A run in the conversation: its card (steps, status, usage), what it waits on, and, only once it
 * is over, the written summary of what it did (read from the backend, which keeps it with the run). The card is updated as the run's events arrive.
 */
export function buildRunActivity(
  view: RunView,
  isActiveRun: boolean,
  activity: RunActivityRecord = NO_ACTIVITY,
  request = "",
): ThreadItem[] {
  const items: ThreadItem[] = [
    {
      kind: "execution",
      id: `${view.runId || "pending"}-execution`,
      run: view,
      isActive: isActiveRun,
      events: activity.events,
      note: activity.note,
      request,
      responses: activity.responses,
    },
  ];
  // A person is asked even while the steps load: the run can't go on without them.
  if (view.phase === "needs_input") items.push(...buildWaitingItems(view, isActiveRun));
  if (TERMINAL_PHASES.has(view.phase) && view.stepsSource !== "loading") {
    items.push({ kind: "execution_summary", id: `${view.runId}-summary`, runId: view.runId });
  }
  return items;
}

/** What the person typed for the run reported at `index`: the last message they sent before it. */
export function findRequest(messages: readonly ConversationMessage[], index: number): string {
  for (let position = index - 1; position >= 0; position -= 1) {
    const message = messages[position];
    if (message.kind === "user") return message.text;
  }
  return "";
}

/**
 * The run each assistant message reports (the run started since the last user message), and the
 * activity each run kept with its outcome message once it was over.
 */
function pairRunsWithOutcomes(messages: readonly ConversationMessage[]): {
  runOfMessage: ReadonlyMap<number, string>;
  keptActivity: ReadonlyMap<string, RunActivityRecord>;
} {
  const runOfMessage = new Map<number, string>();
  const keptActivity = new Map<string, RunActivityRecord>();
  let currentRunId: string | null = null;
  messages.forEach((message, index) => {
    if (message.kind === "user") currentRunId = null;
    else if (message.kind === "run_activity") currentRunId = message.runId;
    else if (message.kind === "assistant" && currentRunId) {
      runOfMessage.set(index, currentRunId);
      if (message.activity && !keptActivity.has(currentRunId)) {
        keptActivity.set(currentRunId, {
          events: message.activity,
          responses: message.humanResponses ?? [],
          note: null,
        });
      }
    }
  });
  return { runOfMessage, keptActivity };
}

function buildExecutionMeta(
  view: RunView,
  activity: RunActivityRecord,
): NonNullable<Extract<ThreadItem, { kind: "outcome" }>["execution"]> {
  return {
    runId: view.runId,
    workflowName: view.workflowName,
    workflowVersion: view.workflowVersion ?? null,
    totalTokens: deriveExecutionDetails(view, activity.events).totalTokens,
    tokenLimit: view.tokenLimit ?? null,
  };
}

/** Turns the conversation and the runs it contains into what the thread renders, in order. */
export function buildThread({
  messages,
  runViewsById,
  activeRunId,
  liveActivity = null,
  pendingRunView = null,
}: BuildThreadInput): ThreadItem[] {
  const { runOfMessage, keptActivity } = pairRunsWithOutcomes(messages);
  const activityOf = (runId: string): RunActivityRecord =>
    (runId === activeRunId ? liveActivity : null) ?? keptActivity.get(runId) ?? NO_ACTIVITY;

  const items = messages.flatMap((message, index): ThreadItem[] => {
    switch (message.kind) {
      case "user":
        return [
          {
            kind: "user",
            id: message.id,
            text: message.text,
            fileNames: message.attachments.map((attachment) => attachment.name),
          },
        ];
      case "assistant": {
        const result =
          message.tone === "default" && !message.generatedFiles && !message.resume
            ? parseRequirementsResult(message.text)
            : null;
        if (result) return [{ kind: "result", id: message.id, result }];
        const runId = runOfMessage.get(index);
        const view = runId ? runViewsById[runId] : undefined;
        return [
          {
            kind: "outcome",
            id: message.id,
            message,
            request: findRequest(messages, index),
            execution:
              view && runId && message.isWorkflowOutput
                ? buildExecutionMeta(view, activityOf(runId))
                : null,
          },
        ];
      }
      case "run_activity": {
        const view = runViewsById[message.runId];
        return view
          ? buildRunActivity(
              view,
              message.runId === activeRunId,
              activityOf(message.runId),
              findRequest(messages, index),
            )
          : [];
      }
      // The simulated prototype's cards: the real flow never creates them.
      case "execution":
      case "result":
        return [];
    }
  });
  if (pendingRunView) {
    items.push(
      ...buildRunActivity(
        pendingRunView,
        true,
        NO_ACTIVITY,
        findRequest(messages, messages.length),
      ),
    );
  }
  return items;
}
