import { AppError, reportError, toAppError } from "../../../errors";
import type { AppDispatch, RootState } from "../../../store/store";
import { toastShown } from "../../notifications";
import { selectWorkflowSummaries } from "../../workflows";
import {
  answerRunInput,
  cancelRun,
  decideRunApproval,
  fetchRun,
  fetchRunJournal,
} from "../api/runsApi";
import type { PendingApproval, ToolCallDecision } from "../approvals/runApprovals";
import type { HumanResponse } from "../humanInput/humanResponses";
import type {
  InputAnswer,
  PendingInputRequest,
  QuestionAnswer,
} from "../humanInput/runInputRequests";
import {
  describeResumedRunRequest,
  INPUT_FORBIDDEN_MESSAGE,
  INPUT_STARTER_ONLY_MESSAGE,
  INPUT_NO_LONGER_OPEN_MESSAGE,
  describePartlySentAnswers,
} from "../thread/workspaceCopy";
import { deriveRunView } from "../runView/deriveRunView";
import { loadRunDefinition } from "../services/runDefinitionLoader";
import { getAttachmentFile, revokeAttachmentPreviews } from "../attachmentRules";
import {
  buildDocumentInstruction,
  DOCUMENT_SERVICES_UNAVAILABLE_MESSAGE,
  ingestDocuments,
  type DocumentProgressListener,
  type DocumentReference,
} from "../documents/documentPipeline";
import { RAG_MAX_DOCUMENT_IDS } from "../../tools";
import { getDocumentServices } from "../documents/documentServices";
import { readActivityEvent, type ActivityKind } from "../liveActivity/runActivity";
import { getRunEventSource } from "../liveActivity/runEventSource";
import { chooseWorkflowForRequest } from "../routing/chooseWorkflowForRequest";
import { aiWorkspaceService } from "../services/aiWorkspaceService";
import { isStarterOnlyRefusal } from "../services/accountRuns";
import { describeResumeFailure } from "../services/runResume";
import {
  executeWorkflowRun,
  followWorkflowRun,
  resumeWorkflowRun,
  toRunPhase,
  type ExecuteRunOptions,
  type RunOutcome,
} from "../services/workflowRunExecutor";
import { getSubmitBlocker } from "../submitValidation";
import type {
  ApprovalDecision,
  ChatAttachment,
  JournalEntry,
  RunHandle,
  RunReference,
  RunSnapshot,
  SubmitPayload,
} from "../types";
import {
  answerDocumentProgressed,
  answerEnded,
  answerStarted,
  approvalDecisionSubmitted,
  assistantReplied,
  conversationReset,
  documentProgressUpdated,
  documentsAdded,
  documentsProcessed,
  pendingDefinitionFailed,
  pendingDefinitionLoaded,
  requestSubmitted,
  runEventReceived,
  runActivityNoted,
  runActivityReceived,
  runActivityStarted,
  approvalDecided,
  inputAnswered,
  humanResponded,
  runCancelFailed,
  runCancelRequested,
  runDefinitionFailed,
  runDefinitionLoaded,
  runPending,
  runProgressed,
  runResumed,
  runRetried,
  runOpened,
  runTracked,
  selectActiveRun,
  selectActiveTrackedRun,
  selectAnswerInProgress,
  selectConversationDocuments,
  selectLiveActivity,
  selectConversationMessages,
  selectIsBusy,
  selectTrackedRunsById,
  workflowSubmitted,
} from "./aiWorkspaceSlice";

type WorkspaceThunk<Result = void> = (dispatch: AppDispatch, getState: () => RootState) => Result;

export const NO_OPEN_QUESTION_MESSAGE = "No agent is waiting for an answer any more.";
export const ANSWER_IN_PROGRESS_MESSAGE = "Wait until your other answer has been sent.";

export const DECISION_FAILED_MESSAGE =
  "Your decision couldn't be submitted. Retry this step to continue.";

/**
 * At most one run is ever active, so its handle lives here rather than in Redux state
 * (handles are not serializable). `latestRequestToken` lets a request that was superseded or
 * reset while it was being interpreted discard its late result.
 */
let activeRunHandle: RunHandle | null = null;
let activeRequestAbort: AbortController | null = null;
let latestRequestToken = 0;

function cancelActiveRun() {
  activeRunHandle?.cancel();
  activeRunHandle = null;
  // Stops waiting on a workflow run; the run itself keeps going on the server.
  activeRequestAbort?.abort();
  activeRequestAbort = null;
}

export const ATTACHMENT_UNAVAILABLE_MESSAGE =
  "An attached document is no longer available. Attach it again to send your message.";

/** What a finished run says in the conversation: its result, or why there is none and what to do. */
function describeOutcome(
  outcome: RunOutcome,
  retryPayload: SubmitPayload | null,
): Parameters<typeof assistantReplied>[0] {
  const generatedFiles =
    outcome.artifacts.length > 0 ? { run: outcome.run, files: outcome.artifacts } : undefined;
  if (outcome.kind === "result") {
    return {
      message: outcome.text,
      tone: "default",
      retryPayload: null,
      generatedFiles,
      isWorkflowOutput: true,
      outputRun: outcome.run,
    };
  }
  return {
    message: outcome.message,
    tone: "error",
    retryPayload: outcome.canRetry ? retryPayload : null,
    resume: outcome.canResume ? outcome.run : undefined,
    generatedFiles,
  };
}

/** Forwards status snapshots; the live journal is merged through the event source. */
function createProgressDispatcher(
  dispatch: AppDispatch,
  isCurrent: () => boolean,
): NonNullable<ExecuteRunOptions["onProgress"]> {
  return ({ snapshot }) => {
    if (isCurrent()) dispatch(runProgressed({ runId: snapshot.id, snapshot, journal: [] }));
  };
}

interface DocumentSteps {
  onProgress: DocumentProgressListener;
  /** New attachments are indexed. */
  onIndexed: (documents: DocumentReference[]) => void;
}

/**
 * The instruction to run with. Documents are never sent with the run, and the browser never
 * queries them: new attachments are ingested first (the run waits until all of them are indexed),
 * then the instruction lists the conversation's documents (the new ones and those attached
 * earlier) for the agents to read with their `rag_search` tool. A conversation without documents
 * runs the message as it is.
 */
async function prepareRunInstruction(
  projectId: string,
  attachments: readonly ChatAttachment[],
  earlierDocuments: readonly DocumentReference[],
  instruction: string,
  signal: AbortSignal,
  steps: DocumentSteps,
): Promise<string> {
  if (attachments.length === 0 && earlierDocuments.length === 0) return instruction;
  const services = getDocumentServices();
  if (!services) throw new AppError("UNKNOWN_ERROR", DOCUMENT_SERVICES_UNAVAILABLE_MESSAGE);
  let newDocuments: DocumentReference[] = [];
  if (attachments.length > 0) {
    const files: File[] = [];
    for (const attachment of attachments) {
      const file = getAttachmentFile(attachment.id);
      if (!file) throw new AppError("VALIDATION_ERROR", ATTACHMENT_UNAVAILABLE_MESSAGE);
      files.push(file);
    }
    newDocuments = await ingestDocuments({
      projectId,
      files,
      services,
      signal,
      onProgress: steps.onProgress,
    });
    steps.onIndexed(newDocuments);
  }
  const newIds = new Set(newDocuments.map((document) => document.id));
  // rag_search reads at most RAG_MAX_DOCUMENT_IDS documents: the most recent ones.
  const documents = [
    ...earlierDocuments.filter((document) => !newIds.has(document.id)),
    ...newDocuments,
  ].slice(-RAG_MAX_DOCUMENT_IDS);
  return buildDocumentInstruction(instruction, documents);
}

interface ActivityFollower {
  /** Starts following the run's live activity (passed to the executor). */
  onRunStarted: (run: RunReference) => void;
  /**
   * Adds the run's journal, read for its outcome (passed to the executor). It holds every event,
   * so whatever the live stream missed (another reader took it off the shared queue, or it came
   * after following stopped) is filled in.
   */
  onJournal: (journal: readonly JournalEntry[]) => void;
  /** Updates run state during polling without adding duplicate live activity events. */
  onJournalProgress: (journal: readonly JournalEntry[]) => void;
  /** The run is over: waits for its last waiting events, then stops following. */
  finish: () => Promise<void>;
}

/**
 * Follows a run's live activity through the registered event source, if any, into the store.
 * Following can't fail the request: the run's outcome is read separately.
 */
function createActivityFollower(
  dispatch: AppDispatch,
  getState: () => RootState,
  signal: AbortSignal,
  isCurrent: () => boolean,
): ActivityFollower {
  const source = getRunEventSource();
  let following: Promise<void> = Promise.resolve();
  let followedRun: RunReference | null = null;
  let markFinished = () => undefined as void;
  const finished = new Promise<void>((resolve) => {
    markFinished = resolve;
  });
  const updateTrackedJournal = (journal: readonly JournalEntry[]) => {
    if (!followedRun || !isCurrent()) return;
    const tracked = selectTrackedRunsById(getState())[followedRun.runId];
    if (tracked?.snapshot) {
      dispatch(
        runProgressed({
          runId: followedRun.runId,
          snapshot: tracked.snapshot,
          journal: [...journal],
        }),
      );
    }
  };
  return {
    onRunStarted: (run) => {
      if (!isCurrent()) return;
      followedRun = run;
      if (!source) return;
      dispatch(runActivityStarted(run));
      following = source
        .follow(
          run,
          {
            onEvent: (event) => {
              if (isCurrent()) dispatch(runActivityReceived(event));
            },
            onJournal: (entries) => {
              if (!isCurrent()) return;
              const tracked = selectTrackedRunsById(getState())[run.runId];
              if (tracked?.snapshot) {
                dispatch(
                  runProgressed({
                    runId: run.runId,
                    snapshot: tracked.snapshot,
                    journal: [...entries],
                  }),
                );
              }
            },
            onNote: (note) => {
              if (isCurrent()) dispatch(runActivityNoted({ runId: run.runId, note }));
            },
          },
          signal,
          finished,
        )
        .catch((thrownError: unknown) => {
          if (!signal.aborted) {
            reportError(toAppError(thrownError), { action: "aiWorkspace/followRunActivity" });
          }
        });
    },
    onJournalProgress: updateTrackedJournal,
    onJournal: (journal) => {
      updateTrackedJournal(journal);
      if (!followedRun || !isCurrent()) return;
      for (const entry of journal) {
        const event = readActivityEvent(entry, followedRun.runId);
        if (event) dispatch(runActivityReceived(event));
      }
    },
    finish: async () => {
      markFinished();
      await following;
    },
  };
}

/** The followed run's activity, to keep with the message that reports the run. */
/** A step's title from the workflow definitions loaded for the conversation's runs; else its id. */
function nameStep(getState: () => RootState): (stepId: string) => string {
  return (stepId) => {
    for (const tracked of Object.values(selectTrackedRunsById(getState()))) {
      const step = tracked?.definition?.steps.find((candidate) => candidate.id === stepId);
      if (step?.label) return step.label;
    }
    return stepId;
  };
}

function readActivity(getState: () => RootState) {
  return selectLiveActivity(getState())?.events;
}

/** What the person told the followed run's agents, kept with its activity. */
function readResponses(getState: () => RootState) {
  return selectLiveActivity(getState())?.responses;
}

export interface SubmitRequestInput extends SubmitPayload {
  projectId: string | null;
  /** The workflow the request runs; chosen by the person from the project's workflows. */
  workflowId: string | null;
  /** Auto mode: the platform chooses the workflow from the request, and `workflowId` is unused. */
  isAutoRouted?: boolean;
  /** The project phase chosen in the top bar, if any: Auto mode then chooses only among its workflows. */
  phaseId?: string;
}

/**
 * Runs the request through a workflow of the active project (the chosen one, or the one Auto mode
 * picks) and posts what comes back.
 * Every message runs the workflow, follow-ups included; the agents read the conversation's
 * documents themselves. The conversation shows the assistant working until the answer is in.
 */
export function submitRequest(input: SubmitRequestInput): WorkspaceThunk<Promise<void>> {
  return async (dispatch, getState) => {
    const { projectId, attachments, isAutoRouted = false } = input;
    const text = input.text.trim();
    // Blank input and duplicate submissions while a request is in flight are rejected here
    // as well as in the UI, so no caller can start two overlapping runs.
    if ((!text && attachments.length === 0) || selectIsBusy(getState())) return;
    const blocker = getSubmitBlocker({
      projectId,
      workflowId: input.workflowId,
      attachmentCount: attachments.length,
      documentsAvailable: getDocumentServices() !== null,
      isAutoRouted,
    });
    const selectedWorkflowId = isAutoRouted ? null : input.workflowId;
    if (blocker || !projectId || (!isAutoRouted && !selectedWorkflowId)) {
      reportError(
        new AppError("VALIDATION_ERROR", blocker ?? "A project and a workflow are required."),
        { action: "aiWorkspace/submitRequest" },
      );
      return;
    }

    latestRequestToken += 1;
    const requestToken = latestRequestToken;
    cancelActiveRun();
    const payload: SubmitPayload = { text, attachments };
    dispatch(requestSubmitted(payload));
    const abortController = new AbortController();
    activeRequestAbort = abortController;

    const conversationDocuments = selectConversationDocuments(getState());
    // Documents indexed in another project can't be searched from this one.
    const earlierDocuments =
      conversationDocuments?.projectId === projectId ? conversationDocuments.documents : [];
    const isCurrent = () => requestToken === latestRequestToken;

    // Auto chooses before anything else happens: without a workflow no document is indexed.
    const chosen = selectedWorkflowId
      ? {
          id: selectedWorkflowId,
          name:
            selectWorkflowSummaries(getState()).find(
              (workflow) => workflow.id === selectedWorkflowId,
            )?.name ?? "",
        }
      : await chooseWorkflowForRequest(dispatch, getState, {
          projectId,
          ...(input.phaseId ? { phaseId: input.phaseId } : {}),
          payload,
          signal: abortController.signal,
          isCurrent,
        });
    if (!chosen) {
      if (activeRequestAbort === abortController) activeRequestAbort = null;
      return;
    }
    const { id: workflowId, name: workflowName } = chosen;
    dispatch(workflowSubmitted({ projectId, workflowId }));
    const sourceDocuments = attachments.map((attachment) => attachment.name);
    dispatch(runPending({ workflowName, sourceDocuments, startedAtMs: Date.now() }));

    // The workflow's steps and agents are read at once, so they show while the run is starting and
    // its progress has names to show. Until the backend accepts the run they belong to the pending
    // request; afterwards, to the run.
    let startedRunId: string | null = null;
    void loadRunDefinition(projectId, workflowId).then(
      (definition) => {
        if (requestToken !== latestRequestToken) return;
        dispatch(
          startedRunId
            ? runDefinitionLoaded({ runId: startedRunId, definition })
            : pendingDefinitionLoaded(definition),
        );
      },
      (thrownError: unknown) => {
        if (requestToken !== latestRequestToken) return;
        reportError(toAppError(thrownError), { action: "aiWorkspace/loadRunDefinition" });
        dispatch(
          startedRunId ? runDefinitionFailed({ runId: startedRunId }) : pendingDefinitionFailed(),
        );
      },
    );

    try {
      const instruction = await prepareRunInstruction(
        projectId,
        attachments,
        earlierDocuments,
        text,
        abortController.signal,
        {
          onProgress: (progress) => {
            if (isCurrent()) dispatch(documentProgressUpdated(progress));
          },
          onIndexed: (documents) => {
            if (isCurrent()) dispatch(documentsAdded({ projectId, documents }));
          },
        },
      );
      if (!isCurrent()) return;
      dispatch(documentsProcessed());
      const activity = createActivityFollower(
        dispatch,
        getState,
        abortController.signal,
        isCurrent,
      );
      let outcome: RunOutcome;
      try {
        outcome = await executeWorkflowRun(
          {
            projectId,
            workflowId,
            instruction,
          },
          abortController.signal,
          {
            onStarted: (snapshot) => {
              if (!isCurrent()) return;
              startedRunId = snapshot.id;
              dispatch(
                runTracked({
                  snapshot,
                  projectId,
                  workflowName,
                  sourceDocuments,
                  startedAtMs: Date.now(),
                }),
              );
            },
            onRunStarted: activity.onRunStarted,
            onJournal: activity.onJournal,
            onJournalProgress: activity.onJournalProgress,
            onProgress: createProgressDispatcher(dispatch, isCurrent),
            stepName: nameStep(getState),
          },
        );
      } finally {
        await activity.finish();
      }
      if (requestToken !== latestRequestToken) return;
      dispatch(
        assistantReplied({
          ...describeOutcome(outcome, payload),
          activity: readActivity(getState),
          humanResponses: readResponses(getState),
        }),
      );
    } catch (thrownError) {
      if (requestToken !== latestRequestToken) return;
      const error = toAppError(thrownError);
      reportError(error, { action: "aiWorkspace/submitRequest" });
      dispatch(
        assistantReplied({
          message: error.message,
          tone: "error",
          retryPayload: payload,
          activity: readActivity(getState),
          humanResponses: readResponses(getState),
        }),
      );
    } finally {
      if (activeRequestAbort === abortController) activeRequestAbort = null;
    }
  };
}

/**
 * The Try again offer on the message that offers to resume `run`, to be read before the resume
 * starts (starting it takes the offers off that message). The message the resume ends with carries
 * it on, so Try again is still there if the resume fails or is refused, and gone once it succeeds.
 */
function readRetryOffer(getState: () => RootState, run: RunReference): SubmitPayload | null {
  const offering = selectConversationMessages(getState()).find(
    (message) =>
      message.kind === "assistant" &&
      message.resume?.projectId === run.projectId &&
      message.resume.runId === run.runId,
  );
  return offering?.kind === "assistant" ? offering.retryPayload : null;
}

/**
 * Continues a stopped run on the backend (the same run, not a new one, from the step it stopped
 * at) and posts what it comes to. If the resume request fails for a reason that may pass, the
 * message offers to resume again; a run the backend refuses is explained instead.
 */
export function resumeInterruptedRun(run: RunReference): WorkspaceThunk<Promise<void>> {
  return async (dispatch, getState) => {
    if (selectIsBusy(getState())) return;

    latestRequestToken += 1;
    const requestToken = latestRequestToken;
    cancelActiveRun();
    const retryOffer = readRetryOffer(getState, run);
    dispatch(runResumed(run));
    const abortController = new AbortController();
    activeRequestAbort = abortController;
    let isFollowingRunningRun = false;

    const activity = createActivityFollower(
      dispatch,
      getState,
      abortController.signal,
      () => requestToken === latestRequestToken,
    );
    try {
      let outcome: RunOutcome;
      try {
        outcome = await resumeWorkflowRun(run, abortController.signal, {
          onRunStarted: activity.onRunStarted,
          onJournal: activity.onJournal,
          onJournalProgress: activity.onJournalProgress,
          onProgress: createProgressDispatcher(dispatch, () => requestToken === latestRequestToken),
          stepName: nameStep(getState),
        });
      } finally {
        await activity.finish();
      }
      if (requestToken !== latestRequestToken) return;
      dispatch(
        assistantReplied({
          ...describeOutcome(outcome, retryOffer),
          activity: readActivity(getState),
          humanResponses: readResponses(getState),
        }),
      );
    } catch (thrownError) {
      if (requestToken !== latestRequestToken) return;
      const error = toAppError(thrownError);
      reportError(error, { action: "aiWorkspace/resumeRun" });
      const failure = await describeResumeFailure(error, run, abortController.signal);
      if (requestToken !== latestRequestToken) return;
      if (failure.kind === "already_running") {
        // Someone else (another tab, another person) resumed it first: follow it instead.
        isFollowingRunningRun = true;
      } else {
        dispatch(
          assistantReplied({
            message: failure.message,
            tone: "error",
            retryPayload: retryOffer,
            // The run is as it was, so a failure that may pass (no permission yet, a lost
            // connection) offers Resume again; a run the backend refuses or lost does not.
            resume: failure.kind === "forbidden" || failure.kind === "other" ? run : undefined,
            activity: readActivity(getState),
            humanResponses: readResponses(getState),
          }),
        );
      }
    } finally {
      if (activeRequestAbort === abortController) activeRequestAbort = null;
    }
    if (isFollowingRunningRun) await followRunToTheEnd(dispatch, getState, run, null, retryOffer);
  };
}

/** How an earlier attempt of a resumed run stopped: no longer where the run stands. */
const RUN_STOP_KINDS: ReadonlySet<ActivityKind> = new Set([
  "run_failed",
  "run_interrupted",
  "run_cancelled",
]);

/** A run resumed outside the chat (from History), to be followed in the AI Workspace. */
export interface ResumedRun {
  run: RunReference;
  workflowId: string;
  workflowName: string;
  /** The run as the resume request answered; null when it didn't describe it. */
  snapshot: RunSnapshot | null;
  /** What the run was asked, as its journal records it; "" when it doesn't. */
  prompt: string;
  /** The documents the run was asked to read. */
  documents: DocumentReference[];
  /** The run's journal as far as it was read: what happened before the run is followed here. */
  journal: readonly JournalEntry[];
}

/**
 * Opens a resumed run in the conversation and follows it as any run of the chat: its steps (those
 * already done show as done), live activity, approvals, questions and outcome. It is on screen as
 * soon as this returns. False, and nothing changes, while another request is in flight.
 */
export function followResumedRun(resumedRun: ResumedRun): WorkspaceThunk<boolean> {
  return (dispatch, getState) => {
    if (selectIsBusy(getState())) return false;
    const { run, workflowId, workflowName, snapshot, prompt, documents, journal } = resumedRun;
    const sourceDocuments = documents.map((document) => document.fileName);
    // Read before the run is followed, which takes the offers off the message that has them.
    const retryOffer =
      readRetryOffer(getState, run) ?? (prompt ? { text: prompt, attachments: [] } : null);
    dispatch(
      runOpened({
        snapshot: snapshot ?? { id: run.runId, status: "Pending", currentStep: null },
        projectId: run.projectId,
        workflowId,
        workflowName,
        request: prompt || describeResumedRunRequest(workflowName),
        sourceDocuments,
        startedAtMs: Date.now(),
      }),
    );
    // The steps already done show as done at once, without waiting for the first poll.
    const tracked = selectTrackedRunsById(getState())[run.runId];
    if (tracked?.snapshot) {
      dispatch(
        runProgressed({ runId: run.runId, snapshot: tracked.snapshot, journal: [...journal] }),
      );
    }
    // Follow-ups read the run's documents, as they would after a run started here.
    if (documents.length > 0) {
      dispatch(documentsAdded({ projectId: run.projectId, documents }));
    }
    void loadRunDefinition(run.projectId, workflowId).then(
      (definition) => dispatch(runDefinitionLoaded({ runId: run.runId, definition })),
      (thrownError: unknown) => {
        reportError(toAppError(thrownError), { action: "aiWorkspace/loadRunDefinition" });
        dispatch(runDefinitionFailed({ runId: run.runId }));
      },
    );
    void followRunToTheEnd(dispatch, getState, run, snapshot, retryOffer);
    // A live source reports only what happens from now on, so the activity of the steps already
    // done comes from the journal; an event it reports again is kept once. The journal may not
    // record the resume yet, so how the run stopped before is left out.
    for (const entry of journal) {
      const event = readActivityEvent(entry, run.runId);
      if (event && !RUN_STOP_KINDS.has(event.kind)) dispatch(runActivityReceived(event));
    }
    return true;
  };
}

let isCheckingResumeOffers = false;

/**
 * When the workspace is opened again, the runs its messages offer to resume are read before Resume
 * is offered again (one request per run; none when nothing is offered). A run that is no longer
 * stopped (it was resumed elsewhere, or has since ended) is followed instead: its progress and
 * journal show, and the message it ends with says what can be done now. Unreadable runs keep their offer.
 */
export function checkResumeOffers(): WorkspaceThunk<Promise<void>> {
  return async (dispatch, getState) => {
    if (isCheckingResumeOffers || selectIsBusy(getState())) return;
    const offered = selectConversationMessages(getState()).flatMap((message) =>
      message.kind === "assistant" && message.resume ? [message.resume] : [],
    );
    if (offered.length === 0) return;
    isCheckingResumeOffers = true;
    try {
      for (const run of offered) {
        let snapshot: RunSnapshot | null;
        try {
          snapshot = await fetchRun(run.projectId, run.runId);
        } catch (thrownError) {
          reportError(toAppError(thrownError), { action: "aiWorkspace/checkResumeOffer" });
          continue;
        }
        let phase: ReturnType<typeof toRunPhase>;
        try {
          phase = toRunPhase(snapshot?.status ?? "");
        } catch {
          continue;
        }
        if (phase === "failed" || phase === "interrupted") continue;
        if (selectIsBusy(getState())) return;
        await followRunToTheEnd(dispatch, getState, run, snapshot);
        return;
      }
    } finally {
      isCheckingResumeOffers = false;
    }
  };
}

/**
 * Asks the backend to cancel the run on screen. The view shows "cancelling" while the request is
 * in flight and the run's own status takes over once the backend reports it; a refusal is
 * reported and the run carries on. A run nobody is waiting on any more (one that was paused for
 * a person) is followed to its end here, so the cancellation shows.
 */
export function cancelActiveWorkflowRun(): WorkspaceThunk<Promise<void>> {
  return async (dispatch, getState) => {
    const tracked = selectActiveTrackedRun(getState());
    if (!tracked || tracked.cancel === "requested") return;
    const { reference } = tracked;
    dispatch(runCancelRequested({ runId: reference.runId }));
    try {
      await cancelRun(reference.projectId, reference.runId);
    } catch (thrownError) {
      const error = toAppError(thrownError);
      reportError(error, { action: "aiWorkspace/cancelRun" });
      dispatch(runCancelFailed({ runId: reference.runId }));
      dispatch(toastShown(`The workflow could not be cancelled. ${error.message}`, "error"));
      return;
    }
    if (activeRequestAbort) return;
    await followRunToTheEnd(dispatch, getState, reference);
  };
}

/** Waits for a run nobody is following and posts what it came to. */
/**
 * Follows the run with its live activity, like the request that started it. Everything before the
 * first wait happens at once, so the activity is on screen before the caller records a response.
 */
async function followRunToTheEnd(
  dispatch: AppDispatch,
  getState: () => RootState,
  run: RunReference,
  /** The run's state just read, if any: following starts from it instead of waiting a poll. */
  latest: RunSnapshot | null = null,
  /** Try again, carried over from the message that offered to resume this run (read before it is taken off). */
  retryOffer: SubmitPayload | null = readRetryOffer(getState, run),
): Promise<void> {
  latestRequestToken += 1;
  const requestToken = latestRequestToken;
  const isCurrent = () => requestToken === latestRequestToken;
  const abortController = new AbortController();
  activeRequestAbort = abortController;
  dispatch(runResumed(run));
  const activity = createActivityFollower(dispatch, getState, abortController.signal, isCurrent);
  activity.onRunStarted(run);
  try {
    let outcome: RunOutcome;
    try {
      outcome = await followWorkflowRun(
        run,
        abortController.signal,
        {
          onJournal: activity.onJournal,
          onJournalProgress: activity.onJournalProgress,
          onProgress: createProgressDispatcher(dispatch, isCurrent),
          stepName: nameStep(getState),
        },
        latest,
      );
    } finally {
      await activity.finish();
    }
    if (!isCurrent()) return;
    dispatch(
      assistantReplied({
        ...describeOutcome(outcome, retryOffer),
        activity: readActivity(getState),
        humanResponses: readResponses(getState),
      }),
    );
  } catch (thrownError) {
    if (!isCurrent()) return;
    const error = toAppError(thrownError);
    reportError(error, { action: "aiWorkspace/followRun" });
    dispatch(
      assistantReplied({
        message: error.message,
        tone: "error",
        retryPayload: retryOffer,
        activity: readActivity(getState),
        humanResponses: readResponses(getState),
      }),
    );
  } finally {
    if (activeRequestAbort === abortController) activeRequestAbort = null;
  }
}

/**
 * Answers a question an agent asked (`ask_human`): the one `inputId` names, else the oldest open
 * one (a reply typed in the message box). It throws when the backend doesn't accept the answer
 * (e.g. 403 without the project's `run.input` permission), and nothing is added to the
 * conversation until it has. The run carries on on the backend: the request that started it is
 * still following it, and a run nobody follows any more is followed here.
 */
/**
 * Reads the run's latest state and journal into the store, and tells whether the question is
 * still waiting. False when they can't be read: the person's answer is then kept to try again.
 */
async function isQuestionClosed(
  dispatch: AppDispatch,
  getState: () => RootState,
  reference: RunReference,
  inputId: string,
): Promise<boolean> {
  const tracked = selectActiveTrackedRun(getState());
  if (!tracked) return false;
  try {
    const [snapshot, journal] = await Promise.all([
      fetchRun(reference.projectId, reference.runId),
      fetchRunJournal(
        reference.projectId,
        reference.runId,
        tracked.journal.at(-1)?.sequence ?? 0,
        REFRESH_JOURNAL_LIMIT,
      ),
    ]);
    if (!snapshot) return false;
    dispatch(runProgressed({ runId: reference.runId, snapshot, journal }));
  } catch (thrownError) {
    reportError(toAppError(thrownError), { action: "aiWorkspace/refreshRun" });
    return false;
  }
  const refreshed = selectActiveTrackedRun(getState());
  if (!refreshed) return true;
  return !deriveRunView(refreshed).inputs.pending.some((request) => request.inputId === inputId);
}

const REFRESH_JOURNAL_LIMIT = 500;

/** File names, as a key: a retry with the same files reuses what was already indexed. */
function describeFiles(files: readonly File[]): string {
  return files.map((file) => `${file.name}:${file.size}`).join("|");
}

/** Documents indexed for an answer that wasn't accepted yet, by question; reused on a retry. */
const documentsIndexedForInput = new Map<string, { key: string; documents: DocumentReference[] }>();

/**
 * Ingests the documents attached to an answer (the same pipeline as a run's attachments, reporting
 * each one's progress) and returns them; nothing when none are attached. They join the
 * conversation's documents too.
 */
async function ingestAnswerDocuments(
  dispatch: AppDispatch,
  projectId: string,
  inputId: string,
  files: readonly File[],
): Promise<DocumentReference[]> {
  if (files.length === 0) return [];
  const key = describeFiles(files);
  const indexed = documentsIndexedForInput.get(inputId);
  if (indexed?.key === key) return indexed.documents;
  const documents = await ingestDocuments({
    projectId,
    files: [...files],
    services: getDocumentServices(),
    signal: new AbortController().signal,
    onProgress: (progress) => dispatch(answerDocumentProgressed(progress)),
  });
  documentsIndexedForInput.set(inputId, { key, documents });
  dispatch(documentsAdded({ projectId, documents }));
  return documents;
}

/**
 * Sends one answer (its documents indexed first). Returns it as the conversation shows it, or null
 * when its question turned out to be closed already. It throws when the answer wasn't accepted.
 */
async function sendAnswer(
  dispatch: AppDispatch,
  getState: () => RootState,
  reference: RunReference,
  inputId: string,
  question: PendingInputRequest | undefined,
  answer: InputAnswer,
): Promise<HumanResponse | null> {
  // While the answer is on its way (documents first) nothing else can answer the run.
  dispatch(answerStarted({ inputId }));
  // Attached documents are indexed before the answer is sent; the answer lists them for the
  // agent's rag_search. A failure here keeps the form and its files, and sends nothing.
  const documents = await ingestAnswerDocuments(
    dispatch,
    reference.projectId,
    inputId,
    answer.files ?? [],
  );
  try {
    await answerRunInput(reference.projectId, reference.runId, inputId, {
      selectedOptions: answer.selectedOptions,
      response: buildDocumentInstruction(answer.response.trim(), documents).trim(),
    });
  } catch (thrownError) {
    const error = toAppError(thrownError);
    if (error.code === "FORBIDDEN") {
      const message = isStarterOnlyRefusal(error)
        ? INPUT_STARTER_ONLY_MESSAGE
        : INPUT_FORBIDDEN_MESSAGE;
      throw new AppError("FORBIDDEN", message, thrownError);
    }
    // Refused as not found or invalid: the question may have been answered or closed meanwhile.
    // Anything else (e.g. the network) keeps the form and the answer, to try again.
    if (
      (error.code === "NOT_FOUND" || error.code === "VALIDATION_ERROR") &&
      (await isQuestionClosed(dispatch, getState, reference, inputId))
    ) {
      return null;
    }
    throw error;
  }
  documentsIndexedForInput.delete(inputId);
  return {
    kind: "input",
    id: inputId,
    agentId: question?.agentId ?? "",
    question: question?.question ?? "",
    selectedOptions: answer.selectedOptions,
    answer: answer.response.trim(),
    documents: documents.map((document) => document.fileName),
  };
}

/**
 * Sends the answers to one or several open questions, in order; the backend resumes the run once
 * its last open question is answered. When one isn't accepted, those before it stay answered, the
 * rest stay open, and it throws saying how many were sent.
 */
export function submitRunInputs(answers: readonly QuestionAnswer[]): WorkspaceThunk<Promise<void>> {
  return async (dispatch, getState) => {
    const tracked = selectActiveTrackedRun(getState());
    if (!tracked) throw new AppError("NOT_FOUND", "There is no running workflow to answer.");
    const { pending } = deriveRunView(tracked).inputs;
    const addressed = answers.map(({ inputId, answer }) => {
      const question = pending.find((request) => request.inputId === inputId) ?? pending[0];
      const answeredId = inputId ?? question?.inputId;
      if (!answeredId) throw new AppError("NOT_FOUND", NO_OPEN_QUESTION_MESSAGE);
      return { answeredId, question, answer };
    });
    if (selectAnswerInProgress(getState())) {
      throw new AppError("VALIDATION_ERROR", ANSWER_IN_PROGRESS_MESSAGE);
    }
    const { reference } = tracked;
    const accepted: HumanResponse[] = [];
    const closedIds: string[] = [];
    let failure: AppError | null = null;
    try {
      for (const { answeredId, question, answer } of addressed) {
        const response = await sendAnswer(
          dispatch,
          getState,
          reference,
          answeredId,
          question,
          answer,
        );
        if (response) accepted.push(response);
        else closedIds.push(answeredId);
        dispatch(inputAnswered({ runId: reference.runId, inputId: answeredId }));
      }
    } catch (thrownError) {
      const error = toAppError(thrownError);
      failure =
        accepted.length === 0
          ? error
          : new AppError(
              error.code,
              describePartlySentAnswers(accepted.length, addressed.length, error.message),
              thrownError,
            );
    } finally {
      dispatch(answerEnded());
    }
    if (closedIds.length > 0) dispatch(toastShown(INPUT_NO_LONGER_OPEN_MESSAGE, "error"));
    // A run nobody follows any more is followed again first, so the answers show with their agent.
    // After a failure it is still waiting for a person: the form stays where it is.
    const following =
      failure || activeRequestAbort ? null : followRunToTheEnd(dispatch, getState, reference);
    accepted.forEach((response) => dispatch(humanResponded({ runId: reference.runId, response })));
    if (failure) throw failure;
    await following;
  };
}

/** One answer, e.g. a reply typed in the message box: to `inputId`, else the oldest open question. */
export function submitRunInput(
  answer: InputAnswer,
  inputId: string | null = null,
): WorkspaceThunk<Promise<void>> {
  return submitRunInputs([{ inputId, answer }]);
}

/**
 * Sends the person's decision on a tool call the run paused for. It throws when the backend
 * doesn't accept it (e.g. 403 without the project's `run.approve` permission), and nothing is
 * added to the conversation until it has. The run carries on on the backend: the request that
 * started it is still following it, and a run nobody follows any more is followed here.
 */
export function decideToolCall(
  approval: PendingApproval,
  decision: ToolCallDecision,
): WorkspaceThunk<Promise<void>> {
  return async (dispatch, getState) => {
    const tracked = selectActiveTrackedRun(getState());
    if (!tracked) throw new AppError("NOT_FOUND", "There is no running workflow to decide on.");
    const { reference } = tracked;
    const alsoApproved = await decideRunApproval(
      reference.projectId,
      reference.runId,
      approval.approvalId,
      decision,
    );
    const approveAllForRun = decision.approved && decision.approveAllForRun;
    // With "approve all", the other requests the backend approved close at once as well.
    new Set([approval.approvalId, ...alsoApproved]).forEach((approvalId) =>
      dispatch(approvalDecided({ runId: reference.runId, approvalId })),
    );
    const following = activeRequestAbort ? null : followRunToTheEnd(dispatch, getState, reference);
    dispatch(
      humanResponded({
        runId: reference.runId,
        response: {
          kind: "approval",
          id: approval.approvalId,
          agentId: approval.agentId,
          toolName: approval.toolName,
          approved: decision.approved,
          approveAllForRun,
          comment: decision.comment.trim(),
        },
      }),
    );
    await following;
  };
}

/** Resumes a failed run from the step that failed. */
export function retryRun(): WorkspaceThunk {
  return (dispatch, getState) => {
    const run = selectActiveRun(getState());
    if (!run || run.status !== "failed") return;

    const failedStepIndex = run.steps.findIndex((step) => step.status === "failed");
    dispatch(runRetried());
    activeRunHandle = aiWorkspaceService.startRun(
      {
        runId: run.id,
        workflow: run.workflow,
        request: run.request,
        fromStepIndex: failedStepIndex,
        attempt: run.attempt + 1,
      },
      (event) => dispatch(runEventReceived(event)),
    );
  };
}

/** Sends the person's decision on the paused step; the run resumes from the service's events. */
export function submitApprovalDecision(
  decision: ApprovalDecision,
  comment: string | null,
): WorkspaceThunk {
  return (dispatch, getState) => {
    const run = selectActiveRun(getState());
    const awaitingStep = run?.steps.find((step) => step.status === "awaiting_approval");
    if (!run || !awaitingStep) return;

    dispatch(approvalDecisionSubmitted({ decision, comment }));
    try {
      activeRunHandle = aiWorkspaceService.resolveApproval(
        { runId: run.id, stepId: awaitingStep.stepId, decision, comment },
        (event) => dispatch(runEventReceived(event)),
      );
    } catch (thrownError) {
      reportError(toAppError(thrownError), { action: "aiWorkspace/resolveApproval" });
      dispatch(
        runEventReceived({
          type: "step_failed",
          runId: run.id,
          stepId: awaitingStep.stepId,
          errorMessage: DECISION_FAILED_MESSAGE,
        }),
      );
    }
  };
}

/** Clears the conversation, stopping anything still executing and releasing attachment previews. */
export function startNewChat(): WorkspaceThunk {
  return (dispatch, getState) => {
    latestRequestToken += 1;
    cancelActiveRun();
    revokeAttachmentPreviews(
      selectConversationMessages(getState()).flatMap((message) =>
        message.kind === "user" ? message.attachments : [],
      ),
    );
    dispatch(conversationReset());
  };
}
