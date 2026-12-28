import type { DocumentProgress, DocumentReference } from "../documents/documentPipeline";
import type { HumanResponse } from "../humanInput/humanResponses";
import { describeHumanResponse } from "../thread/workspaceCopy";
import {
  addActivityEvent,
  isSameRun,
  type ActivityEvent,
  findAgentEntry,
  summarizeActivity,
} from "../liveActivity/runActivity";
import { createSlice, type PayloadAction } from "@reduxjs/toolkit";
import type { RootState } from "../../../store/store";
import type { PendingRun, RunDefinition, TrackedRun } from "../runView/trackedRun";
import type {
  ApprovalDecision,
  JournalEntry,
  RunSnapshot,
  ConversationMessage,
  ExecutionRun,
  RunEvent,
  RunFiles,
  RunReference,
  SubmitPayload,
  WorkflowDefinition,
  WorkflowIntent,
} from "../types";

export interface ConversationDocuments {
  projectId: string;
  documents: DocumentReference[];
}

export interface ProjectWorkflowRef {
  projectId: string;
  workflowId: string;
}

export interface LiveActivity {
  run: RunReference;
  events: ActivityEvent[];
  /** What the event source is doing while it has nothing to show (or why it can't). */
  note: string | null;
  /** Decisions and answers the person gave the run's agents, shown with each agent. */
  responses: HumanResponse[];
}

/** An answer to an agent's question on its way: its documents are indexed first, then it is sent. */
export interface AnswerInProgress {
  inputId: string;
  /** Each attached document's latest stage, in the order reported; empty without documents. */
  documentProgress: DocumentProgress[];
}

interface AiWorkspaceState {
  messages: ConversationMessage[];
  /** True from the moment a request is sent until a workflow is chosen or the request is rejected. */
  isInterpreting: boolean;
  /** True while Auto mode is choosing the request's workflow. */
  isRouting: boolean;
  /** The workflow of the latest request, so Auto can keep a follow-up with it. */
  lastWorkflow: ProjectWorkflowRef | null;
  /** True while the request's attached documents are being ingested, before its run starts. */
  isProcessingDocuments: boolean;
  /** Each attached document's latest stage while it is processed, in the order reported. */
  documentProgress: DocumentProgress[];
  /** Part of `isProcessingDocuments`: every document is indexed and the message is being answered
   * from them. */
  /**
   * The documents attached so far in this conversation, all indexed in `projectId`. Later
   * messages are answered from them too, without uploading them again.
   */
  conversationDocuments: ConversationDocuments | null;
  /** The executing run's activity as it streams in; null when no run is being followed. */
  liveActivity: LiveActivity | null;
  /** Every run in the conversation, so earlier execution cards keep their final state. */
  runsById: Record<string, ExecutionRun>;
  activeRunId: string | null;
  /** Backend runs followed in this conversation, by run id; each keeps its final state. */
  trackedRunsById: Record<string, TrackedRun>;
  activeTrackedRunId: string | null;
  /** The request being started, until the backend accepts it as a run. */
  pendingRun: PendingRun | null;
  /** An answer being sent; no other answer or reply can be sent meanwhile. */
  answerInProgress: AnswerInProgress | null;
  /**
   * The workflow of a run opened from outside the chat (History), so a follow-up runs it without
   * it having to be chosen; a choice the person makes comes before it.
   */
  openedWorkflowId: string | null;
}

const initialState: AiWorkspaceState = {
  messages: [],
  isInterpreting: false,
  isRouting: false,
  lastWorkflow: null,
  isProcessingDocuments: false,
  documentProgress: [],
  conversationDocuments: null,
  liveActivity: null,
  runsById: {},
  activeRunId: null,
  trackedRunsById: {},
  activeTrackedRunId: null,
  pendingRun: null,
  answerInProgress: null,
  openedWorkflowId: null,
};

export function createExecutionRun(
  runId: string,
  request: string,
  workflow: WorkflowDefinition,
  sourceDocuments: string[] = [],
): ExecutionRun {
  return {
    id: runId,
    request,
    workflow,
    status: "running",
    attempt: 1,
    sourceDocuments,
    steps: workflow.steps.map((step) => ({
      stepId: step.id,
      status: "pending",
      durationSeconds: null,
      resultPreview: null,
      errorMessage: null,
      reviews: [],
    })),
  };
}

function nextMessageId(state: AiWorkspaceState): string {
  return `message-${state.messages.length + 1}`;
}

/** What is known of a run when the conversation starts following it. */
interface RunToTrack {
  snapshot: RunSnapshot;
  projectId: string;
  workflowName: string;
  sourceDocuments: string[];
  startedAtMs: number;
}

/** Follows a run from here on, with its progress given a place at the end of the thread. */
function trackRun(
  state: AiWorkspaceState,
  { snapshot, projectId, workflowName, sourceDocuments, startedAtMs }: RunToTrack,
) {
  state.trackedRunsById[snapshot.id] = {
    reference: { projectId, runId: snapshot.id },
    workflowName,
    // What the pending request already read of the workflow carries over, so the steps stay on screen.
    definitionStatus: state.pendingRun?.definitionStatus ?? "loading",
    definition: state.pendingRun?.definition ?? null,
    snapshot,
    journal: [],
    startedAtMs,
    sourceDocuments,
    cancel: "idle",
    decidedApprovalIds: [],
    answeredInputIds: [],
  };
  state.activeTrackedRunId = snapshot.id;
  state.pendingRun = null;
  state.messages.push({ id: nextMessageId(state), kind: "run_activity", runId: snapshot.id });
}

function applyRunEvent(state: AiWorkspaceState, event: RunEvent) {
  // Events from a run that was reset away with the conversation are ignored.
  const run = state.runsById[event.runId];
  if (!run) return;

  if (event.type === "run_completed") {
    run.status = "completed";
    state.messages.push({ id: nextMessageId(state), kind: "result", runId: run.id });
    return;
  }

  const step = run.steps.find((candidate) => candidate.stepId === event.stepId);
  if (!step) return;

  switch (event.type) {
    case "step_started":
      step.status = "running";
      run.status = "running";
      break;
    case "step_completed":
      step.status = "completed";
      step.durationSeconds = event.durationSeconds;
      step.resultPreview = event.resultPreview;
      step.errorMessage = null;
      break;
    case "approval_requested":
      step.status = "awaiting_approval";
      // A new request after a change request is another round in the same step's history.
      step.reviews.push({ request: event.request, decision: null, comment: null });
      run.status = "awaiting_approval";
      break;
    case "step_failed":
      step.status = "failed";
      step.errorMessage = event.errorMessage;
      run.status = "failed";
      break;
  }
}

const aiWorkspaceSlice = createSlice({
  name: "aiWorkspace",
  initialState,
  reducers: {
    requestSubmitted: (state, action: PayloadAction<SubmitPayload>) => {
      state.messages.push({
        id: nextMessageId(state),
        kind: "user",
        text: action.payload.text,
        attachments: action.payload.attachments,
      });
      state.isInterpreting = true;
      state.isProcessingDocuments = action.payload.attachments.length > 0;
      state.documentProgress = [];
    },
    routingStarted: (state) => {
      state.isRouting = true;
    },
    /** Auto mode chose a workflow; the conversation says which before its run starts. */
    workflowAutoSelected: (state, action: PayloadAction<string>) => {
      state.isRouting = false;
      state.messages.push({
        id: nextMessageId(state),
        kind: "assistant",
        text: action.payload,
        tone: "default",
        suggestedIntents: [],
        retryPayload: null,
      });
    },
    /** The request in flight runs this workflow. */
    workflowSubmitted: (state, action: PayloadAction<ProjectWorkflowRef>) => {
      state.lastWorkflow = action.payload;
    },
    /** Newly indexed documents join the conversation's; another project's are replaced. */
    documentsAdded: (state, action: PayloadAction<ConversationDocuments>) => {
      const { projectId, documents } = action.payload;
      const earlier =
        state.conversationDocuments?.projectId === projectId
          ? state.conversationDocuments.documents
          : [];
      const newIds = new Set(documents.map((document) => document.id));
      state.conversationDocuments = {
        projectId,
        documents: [...earlier.filter((document) => !newIds.has(document.id)), ...documents],
      };
    },
    /** A document's ingestion moved on; replaces what was known about that file. */
    documentProgressUpdated: (state, action: PayloadAction<DocumentProgress>) => {
      if (!state.isProcessingDocuments) return;
      const index = state.documentProgress.findIndex(
        (progress) => progress.fileName === action.payload.fileName,
      );
      if (index === -1) state.documentProgress.push(action.payload);
      else state.documentProgress[index] = action.payload;
    },
    /** An answer to the question `inputId` is being sent (its documents indexed first). */
    answerStarted: (state, action: PayloadAction<{ inputId: string }>) => {
      state.answerInProgress = { inputId: action.payload.inputId, documentProgress: [] };
    },
    /** A document attached to the answer being sent moved on. */
    answerDocumentProgressed: (state, action: PayloadAction<DocumentProgress>) => {
      const answer = state.answerInProgress;
      if (!answer) return;
      const index = answer.documentProgress.findIndex(
        (progress) => progress.fileName === action.payload.fileName,
      );
      if (index === -1) answer.documentProgress.push(action.payload);
      else answer.documentProgress[index] = action.payload;
    },
    /** The answer was sent, or couldn't be. */
    answerEnded: (state) => {
      state.answerInProgress = null;
    },
    /** Every attached document is indexed; the run is starting. */
    documentsProcessed: (state) => {
      state.isProcessingDocuments = false;
      state.documentProgress = [];
    },
    clarificationRequested: (
      state,
      action: PayloadAction<{ message: string; suggestedIntents: WorkflowIntent[] }>,
    ) => {
      state.messages.push({
        id: nextMessageId(state),
        kind: "assistant",
        text: action.payload.message,
        tone: "default",
        suggestedIntents: action.payload.suggestedIntents,
        retryPayload: null,
      });
      state.isInterpreting = false;
      state.isProcessingDocuments = false;
      state.documentProgress = [];
    },
    interpretationFailed: (
      state,
      action: PayloadAction<{ message: string; retryPayload: SubmitPayload }>,
    ) => {
      state.messages.push({
        id: nextMessageId(state),
        kind: "assistant",
        text: action.payload.message,
        tone: "error",
        suggestedIntents: [],
        retryPayload: action.payload.retryPayload,
      });
      state.isInterpreting = false;
      state.isProcessingDocuments = false;
      state.documentProgress = [];
    },
    /** The workflow's outcome (its result, or why there is none) ends the request in flight. */
    assistantReplied: (
      state,
      action: PayloadAction<{
        message: string;
        tone: "default" | "error";
        retryPayload: SubmitPayload | null;
        /** An interrupted run that the message offers to resume. */
        resume?: RunReference;
        generatedFiles?: RunFiles;
        isWorkflowOutput?: boolean;
        outputRun?: RunReference;
        /** The run's streamed activity, kept with the message once the run is over. */
        activity?: ActivityEvent[];
        /** What the person told the run's agents, kept with its activity. */
        humanResponses?: HumanResponse[];
      }>,
    ) => {
      state.messages.push({
        id: nextMessageId(state),
        kind: "assistant",
        text: action.payload.message,
        tone: action.payload.tone,
        suggestedIntents: [],
        retryPayload: action.payload.retryPayload,
        resume: action.payload.resume,
        generatedFiles: action.payload.generatedFiles,
        isWorkflowOutput: action.payload.isWorkflowOutput,
        outputRun: action.payload.outputRun,
        activity: action.payload.activity?.length ? action.payload.activity : undefined,
        humanResponses: action.payload.humanResponses?.length
          ? action.payload.humanResponses
          : undefined,
      });
      state.liveActivity = null;
      state.isInterpreting = false;
      state.isRouting = false;
      // A request that never became a run (it was refused) has no run to show.
      state.pendingRun = null;
      state.isProcessingDocuments = false;
      state.documentProgress = [];
    },
    /**
     * An interrupted run (or one that failed on a model provider error) is being continued: the
     * request is in flight again, and no message may offer to resume that run a second time. The
     * message that offered it (a failure that is now being worked on) also stops offering Try again:
     * whatever the resume comes to is posted below it, and that message carries the offers on.
     */
    runResumed: (state, action: PayloadAction<RunReference>) => {
      const { projectId, runId } = action.payload;
      const isThisRun = (run: RunReference | undefined) =>
        run?.projectId === projectId && run.runId === runId;
      state.messages.forEach((message) => {
        if (message.kind !== "assistant") return;
        if (isThisRun(message.resume)) {
          message.resume = undefined;
          message.retryPayload = null;
        }
      });
      state.isInterpreting = true;
    },
    /**
     * The workflow run exists on the backend; its activity is followed from here. Following the
     * same run again (after a person answered it) keeps what was already shown.
     */
    runActivityStarted: (state, action: PayloadAction<RunReference>) => {
      if (state.liveActivity && isSameRun(state.liveActivity.run.runId, action.payload.runId)) {
        return;
      }
      state.liveActivity = { run: action.payload, events: [], note: null, responses: [] };
    },
    runActivityNoted: (state, action: PayloadAction<{ runId: string; note: string | null }>) => {
      if (state.liveActivity?.run.runId !== action.payload.runId) return;
      state.liveActivity.note = action.payload.note;
    },
    /** An event of the followed run; another run's, or a repeat, is ignored. */
    runActivityReceived: (state, action: PayloadAction<ActivityEvent>) => {
      if (!state.liveActivity || !isSameRun(state.liveActivity.run.runId, action.payload.runId)) {
        return;
      }
      state.liveActivity.events = addActivityEvent(state.liveActivity.events, action.payload);
    },
    runStarted: (state, action: PayloadAction<{ run: ExecutionRun; rationale: string }>) => {
      const { run, rationale } = action.payload;
      state.messages.push({
        id: nextMessageId(state),
        kind: "assistant",
        text: rationale,
        tone: "default",
        suggestedIntents: [],
        retryPayload: null,
      });
      state.messages.push({ id: nextMessageId(state), kind: "execution", runId: run.id });
      state.runsById[run.id] = run;
      state.activeRunId = run.id;
      state.isInterpreting = false;
      state.isProcessingDocuments = false;
      state.documentProgress = [];
    },
    runEventReceived: (state, action: PayloadAction<RunEvent>) => {
      applyRunEvent(state, action.payload);
    },
    /**
     * Records the person's decision on the pending review round and shows the step as working
     * again. The events that follow from the service (completed, failed, or a fresh approval
     * request) carry it from there; the decision itself lives in the step's review history.
     */
    approvalDecisionSubmitted: (
      state,
      action: PayloadAction<{ decision: ApprovalDecision; comment: string | null }>,
    ) => {
      const run = state.activeRunId ? state.runsById[state.activeRunId] : null;
      const step = run?.steps.find((candidate) => candidate.status === "awaiting_approval");
      const pendingRound = step?.reviews[step.reviews.length - 1];
      if (!run || !step || !pendingRound || pendingRound.decision !== null) return;

      pendingRound.decision = action.payload.decision;
      pendingRound.comment = action.payload.comment;
      step.status = "running";
      run.status = "running";
    },
    /** Resets the failed step and everything after it so the run resumes from the failure. */
    runRetried: (state) => {
      const run = state.activeRunId ? state.runsById[state.activeRunId] : null;
      if (!run || run.status !== "failed") return;
      const failedStepIndex = run.steps.findIndex((step) => step.status === "failed");
      run.steps.slice(failedStepIndex).forEach((step) => {
        step.status = "pending";
        step.durationSeconds = null;
        step.resultPreview = null;
        step.errorMessage = null;
        // Review history is kept: a retried step is asked again, and the earlier rounds explain why.
      });
      run.status = "running";
      run.attempt += 1;
    },
    /** A request was sent: its workflow's steps are shown (queued) while the backend starts the run. */
    runPending: (
      state,
      action: PayloadAction<{
        workflowName: string;
        sourceDocuments: string[];
        startedAtMs: number;
      }>,
    ) => {
      state.pendingRun = {
        ...action.payload,
        definitionStatus: "loading",
        definition: null,
      };
    },
    pendingDefinitionLoaded: (state, action: PayloadAction<RunDefinition>) => {
      if (!state.pendingRun) return;
      state.pendingRun.definition = action.payload;
      state.pendingRun.definitionStatus = "loaded";
    },
    pendingDefinitionFailed: (state) => {
      if (state.pendingRun) state.pendingRun.definitionStatus = "failed";
    },
    /** A backend run was accepted: it is followed from here, and its progress has a place in the thread. */
    runTracked: (state, action: PayloadAction<RunToTrack>) => {
      trackRun(state, action.payload);
    },
    /**
     * A run from outside the chat (History) is opened here to be followed. It joins the
     * conversation with what it was asked; one the conversation already has becomes the run on
     * screen again, without being listed twice.
     */
    runOpened: (
      state,
      action: PayloadAction<RunToTrack & { workflowId: string; request: string }>,
    ) => {
      const { workflowId, request, ...run } = action.payload;
      state.openedWorkflowId = workflowId;
      state.lastWorkflow = { projectId: run.projectId, workflowId };
      const tracked = state.trackedRunsById[run.snapshot.id];
      if (tracked?.reference.projectId === run.projectId) {
        tracked.snapshot = run.snapshot;
        tracked.cancel = "idle";
        state.activeTrackedRunId = run.snapshot.id;
        return;
      }
      state.messages.push({
        id: nextMessageId(state),
        kind: "user",
        text: request,
        attachments: [],
      });
      trackRun(state, run);
    },
    runDefinitionLoaded: (
      state,
      action: PayloadAction<{ runId: string; definition: RunDefinition }>,
    ) => {
      const tracked = state.trackedRunsById[action.payload.runId];
      if (!tracked) return;
      tracked.definition = action.payload.definition;
      tracked.definitionStatus = "loaded";
    },
    runDefinitionFailed: (state, action: PayloadAction<{ runId: string }>) => {
      const tracked = state.trackedRunsById[action.payload.runId];
      if (tracked) tracked.definitionStatus = "failed";
    },
    /** What a poll saw: the run's latest state and the journal entries written since the last poll. */
    runProgressed: (
      state,
      action: PayloadAction<{ runId: string; snapshot: RunSnapshot; journal: JournalEntry[] }>,
    ) => {
      const tracked = state.trackedRunsById[action.payload.runId];
      if (!tracked) return;
      tracked.snapshot = action.payload.snapshot;
      const lastKnownSequence = tracked.journal.at(-1)?.sequence ?? 0;
      tracked.journal.push(
        ...action.payload.journal.filter((entry) => entry.sequence > lastKnownSequence),
      );
    },
    runCancelRequested: (state, action: PayloadAction<{ runId: string }>) => {
      const tracked = state.trackedRunsById[action.payload.runId];
      if (tracked) tracked.cancel = "requested";
    },
    runCancelFailed: (state, action: PayloadAction<{ runId: string }>) => {
      const tracked = state.trackedRunsById[action.payload.runId];
      if (tracked) tracked.cancel = "failed";
    },
    /** The backend accepted a decision on a tool call; the request is no longer offered. */
    approvalDecided: (state, action: PayloadAction<{ runId: string; approvalId: string }>) => {
      const tracked = state.trackedRunsById[action.payload.runId];
      if (!tracked) return;
      if (!tracked.decidedApprovalIds.includes(action.payload.approvalId)) {
        tracked.decidedApprovalIds.push(action.payload.approvalId);
      }
    },
    /** The backend accepted an answer to an agent's question; the question is no longer asked. */
    inputAnswered: (state, action: PayloadAction<{ runId: string; inputId: string }>) => {
      const tracked = state.trackedRunsById[action.payload.runId];
      if (tracked && !tracked.answeredInputIds.includes(action.payload.inputId)) {
        tracked.answeredInputIds.push(action.payload.inputId);
      }
    },
    /**
     * The backend accepted a person's decision or answer. It is shown with the agent it went to in
     * the run's activity; without an activity to show it in, it is a message of the conversation.
     */
    humanResponded: (state, action: PayloadAction<{ runId: string; response: HumanResponse }>) => {
      const { runId, response } = action.payload;
      if (state.liveActivity && isSameRun(state.liveActivity.run.runId, runId)) {
        // Pinned to the agent's entry now: a later step with the same agent is another entry.
        const { agents } = summarizeActivity(state.liveActivity.events);
        const activityKey = findAgentEntry(agents, response.agentId)?.key ?? "";
        state.liveActivity.responses.push({ ...response, activityKey });
        return;
      }
      state.messages.push({
        id: nextMessageId(state),
        kind: "user",
        text: describeHumanResponse(response),
        attachments: [],
      });
    },
    conversationReset: () => initialState,
  },
});

export const {
  requestSubmitted,
  routingStarted,
  workflowAutoSelected,
  workflowSubmitted,
  documentsProcessed,
  documentProgressUpdated,
  answerStarted,
  answerDocumentProgressed,
  answerEnded,
  assistantReplied,
  runResumed,
  clarificationRequested,
  interpretationFailed,
  runStarted,
  runEventReceived,
  approvalDecisionSubmitted,
  runRetried,
  runPending,
  pendingDefinitionLoaded,
  pendingDefinitionFailed,
  runTracked,
  runOpened,
  runDefinitionLoaded,
  runDefinitionFailed,
  runProgressed,
  runCancelRequested,
  runCancelFailed,
  approvalDecided,
  inputAnswered,
  humanResponded,
  conversationReset,
  documentsAdded,
  runActivityStarted,
  runActivityReceived,
  runActivityNoted,
} = aiWorkspaceSlice.actions;
export const aiWorkspaceReducer = aiWorkspaceSlice.reducer;

export const selectConversationMessages = (state: RootState) => state.aiWorkspace.messages;
export const selectRunsById = (state: RootState) => state.aiWorkspace.runsById;
export const selectActiveRunId = (state: RootState) => state.aiWorkspace.activeRunId;
export const selectActiveRun = (state: RootState): ExecutionRun | null =>
  state.aiWorkspace.activeRunId
    ? (state.aiWorkspace.runsById[state.aiWorkspace.activeRunId] ?? null)
    : null;
export const selectTrackedRunsById = (state: RootState) => state.aiWorkspace.trackedRunsById;
export const selectActiveTrackedRun = (state: RootState): TrackedRun | null =>
  state.aiWorkspace.activeTrackedRunId
    ? (state.aiWorkspace.trackedRunsById[state.aiWorkspace.activeTrackedRunId] ?? null)
    : null;
export const selectPendingRun = (state: RootState) => state.aiWorkspace.pendingRun;
export const selectOpenedWorkflowId = (state: RootState) => state.aiWorkspace.openedWorkflowId;
export const selectIsRouting = (state: RootState) => state.aiWorkspace.isRouting;
export const selectLastWorkflow = (state: RootState) => state.aiWorkspace.lastWorkflow;
export const selectIsInterpreting = (state: RootState) => state.aiWorkspace.isInterpreting;
export const selectIsProcessingDocuments = (state: RootState) =>
  state.aiWorkspace.isProcessingDocuments;
export const selectDocumentProgress = (state: RootState) => state.aiWorkspace.documentProgress;
export const selectAnswerInProgress = (state: RootState) => state.aiWorkspace.answerInProgress;
export const selectConversationDocuments = (state: RootState) =>
  state.aiWorkspace.conversationDocuments;
export const selectLiveActivity = (state: RootState) => state.aiWorkspace.liveActivity;
/** A request in flight (being interpreted, executing, or paused for approval) blocks new submissions. */
export const selectIsBusy = (state: RootState) => {
  const activeRun = selectActiveRun(state);
  return (
    state.aiWorkspace.isInterpreting ||
    activeRun?.status === "running" ||
    activeRun?.status === "awaiting_approval"
  );
};
