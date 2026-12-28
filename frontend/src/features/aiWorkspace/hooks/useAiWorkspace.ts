import { toTextAnswer, type QuestionAnswer } from "../humanInput/runInputRequests";
import { useEffect, useMemo } from "react";
import { useAuth } from "../../../auth/useAuth";
import { reportError, toAppError } from "../../../errors";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { selectActiveProject } from "../../projects/store/projectsSlice";
import { getAttachmentFile, revokeAttachmentPreviews } from "../attachmentRules";
import { getDocumentServices } from "../documents/documentServices";
import { deriveRunView, derivePendingRunView } from "../runView/deriveRunView";
import type { RunView } from "../runView/runViewTypes";
import type { PendingApproval, ToolCallDecision } from "../approvals/runApprovals";
import { buildThread } from "../thread/buildThread";
import type { ThreadItem } from "../thread/threadTypes";
import { WORKING_MESSAGE } from "../thread/workspaceCopy";
import { buildWorkspaceGreeting } from "../greeting";
import { buildQuickActionPrompt, findQuickActionForIntent } from "../quickActions";
import {
  selectActiveRunId,
  selectActiveTrackedRun,
  selectAnswerInProgress,
  selectConversationMessages,
  selectIsBusy,
  selectIsInterpreting,
  selectIsRouting,
  selectPendingRun,
  selectDocumentProgress,
  selectLiveActivity,
  selectOpenedWorkflowId,
  selectIsProcessingDocuments,
  selectRunsById,
  selectTrackedRunsById,
} from "../store/aiWorkspaceSlice";
import { getArtifactFileName, saveRunArtifact } from "../services/artifactDownload";
import {
  cancelActiveWorkflowRun,
  resumeInterruptedRun,
  checkResumeOffers,
  startNewChat,
  submitRequest,
  submitRunInput,
  submitRunInputs,
  decideToolCall,
} from "../store/aiWorkspaceThunks";
import { DOCUMENTS_UNAVAILABLE_MESSAGE, getSubmitBlocker } from "../submitValidation";
import type { ArtifactSummary, RunReference, SubmitPayload, WorkflowIntent } from "../types";
import { useChatComposer } from "./useChatComposer";
import { useNow } from "./useNow";
import { useProjectWorkflows } from "./useProjectWorkflows";
import { useWorkflowSelection } from "./useWorkflowSelection";
import { useWorkspacePhases } from "./useWorkspacePhases";
import { ROUTING_MESSAGE } from "../routing/routingCopy";

const PROCESSING_DOCUMENTS_MESSAGE = "Processing your documents…";

/** Everything the AI Workspace screen needs: the conversation, its runs and the composer. */
export function useAiWorkspace() {
  const dispatch = useAppDispatch();
  const { user } = useAuth();
  const activeProject = useAppSelector(selectActiveProject);
  const messages = useAppSelector(selectConversationMessages);
  const runsById = useAppSelector(selectRunsById);
  const activeRunId = useAppSelector(selectActiveRunId);
  const isInterpreting = useAppSelector(selectIsInterpreting);
  const isRouting = useAppSelector(selectIsRouting);
  const isProcessingDocuments = useAppSelector(selectIsProcessingDocuments);
  const documentProgress = useAppSelector(selectDocumentProgress);
  const liveActivity = useAppSelector(selectLiveActivity);
  const isBusy = useAppSelector(selectIsBusy);
  const trackedRunsById = useAppSelector(selectTrackedRunsById);
  const activeTrackedRun = useAppSelector(selectActiveTrackedRun);
  const pendingRun = useAppSelector(selectPendingRun);
  const answerInProgress = useAppSelector(selectAnswerInProgress);

  const runViewsById = useMemo(() => {
    const views: Record<string, RunView> = {};
    Object.entries(trackedRunsById).forEach(([runId, trackedRun]) => {
      views[runId] = deriveRunView(trackedRun);
    });
    return views;
  }, [trackedRunsById]);
  const pendingRunView = useMemo(
    () => (pendingRun ? derivePendingRunView(pendingRun) : null),
    [pendingRun],
  );
  // Until the backend accepts the request as a run, the view shows the workflow's steps queued.
  const activeRunView =
    pendingRunView ??
    (activeTrackedRun ? (runViewsById[activeTrackedRun.reference.runId] ?? null) : null);
  const isRunWorking = activeRunView?.phase === "running";
  // The message box answers an agent's open question (the oldest, when several are open); a tool
  // call waiting for approval is decided on its card instead.
  const isAwaitingInput =
    activeRunView?.phase === "needs_input" && activeRunView.inputs.pending.length > 0;
  const nowMs = useNow(isRunWorking);

  const projectId = activeProject?.id ?? null;
  const projectName = activeProject?.name ?? null;

  const projectWorkflows = useProjectWorkflows();
  const openedWorkflowId = useAppSelector(selectOpenedWorkflowId);
  // A project without phases changes nothing here: every workflow stays on offer.
  const phases = useWorkspacePhases(
    projectId,
    `${activeRunView?.phase ?? ""}:${activeRunId ?? ""}`,
    projectWorkflows.workflows,
  );
  const workflowSelection = useWorkflowSelection(
    phases.workflows,
    projectWorkflows.isLoading,
    openedWorkflowId,
  );
  const { workflowId, isAuto: isAutoRouted } = workflowSelection;

  // Coming back to the conversation: a run offered for resuming may have moved on meanwhile.
  useEffect(() => {
    void dispatch(checkResumeOffers());
  }, [dispatch]);

  function submit(payload: SubmitPayload) {
    const phaseId = phases.selected?.id;
    void dispatch(
      submitRequest({
        ...payload,
        projectId,
        workflowId,
        isAutoRouted,
        ...(phaseId ? { phaseId } : {}),
      }),
    );
  }

  /**
   * While an agent waits for an answer the message box replies to it instead of starting a run.
   * Attached documents go with the reply (indexed first, then listed in it); once it is accepted
   * they are released, since the reply is not kept as a message of its own.
   */
  function submitMessage(payload: SubmitPayload): void | Promise<void> {
    if (isAwaitingInput) {
      const files = payload.attachments.flatMap(
        (attachment) => getAttachmentFile(attachment.id) ?? [],
      );
      return dispatch(submitRunInput(toTextAnswer(payload.text, files))).then(() =>
        revokeAttachmentPreviews(payload.attachments),
      );
    }
    submit(payload);
    return undefined;
  }

  const documentsAvailable = getDocumentServices() !== null;
  const composer = useChatComposer(
    submitMessage,
    isBusy && !isAwaitingInput,
    (attachmentCount) =>
      isAwaitingInput
        ? attachmentCount > 0 && !documentsAvailable
          ? DOCUMENTS_UNAVAILABLE_MESSAGE
          : null
        : getSubmitBlocker({
            projectId,
            workflowId,
            attachmentCount,
            documentsAvailable,
            isAutoRouted,
          }),
    !isAwaitingInput,
  );

  // Before the backend has accepted the run there is nothing of it to show but that it is starting;
  // so is a run being resumed after its last message. A run already on screen shows its own progress.
  const isStarting =
    isInterpreting && (pendingRun !== null || messages.at(-1)?.kind === "assistant");

  const thread = useMemo(() => {
    const showsLiveActivity = liveActivity !== null && !isProcessingDocuments;
    const items: ThreadItem[] = buildThread({
      messages,
      runViewsById,
      activeRunId: activeTrackedRun?.reference.runId ?? null,
      liveActivity:
        liveActivity && showsLiveActivity
          ? {
              events: liveActivity.events,
              note: liveActivity.note,
              responses: liveActivity.responses,
            }
          : null,
      // Once a request is sent, its run is on screen as a card, with its steps queued.
      pendingRunView: isProcessingDocuments ? null : pendingRunView,
    });
    if (isRouting) {
      items.push({ kind: "working", id: "routing", text: ROUTING_MESSAGE });
    } else if (isInterpreting && isProcessingDocuments) {
      // The attached documents are ingested before the run starts: a card with each one's progress.
      if (documentProgress.length > 0) {
        items.push({ kind: "documents", id: "documents", documents: documentProgress });
      } else {
        items.push({ kind: "working", id: "documents", text: PROCESSING_DOCUMENTS_MESSAGE });
      }
    } else if (isStarting) {
      items.push({ kind: "working", id: "starting", text: WORKING_MESSAGE });
    }
    return items;
  }, [
    messages,
    runViewsById,
    activeTrackedRun,
    pendingRunView,
    isStarting,
    isInterpreting,
    isRouting,
    isProcessingDocuments,
    documentProgress,
    liveActivity,
  ]);

  async function downloadArtifact(run: RunReference, artifact: ArtifactSummary) {
    try {
      await saveRunArtifact(run, artifact);
    } catch (thrownError) {
      const error = toAppError(thrownError);
      reportError(error, { action: "aiWorkspace/downloadArtifact" });
      dispatch(
        toastShown(
          `${getArtifactFileName(artifact)} couldn't be downloaded. ${error.message}`,
          "error",
        ),
      );
    }
  }

  /** Runs a suggested task straight away, e.g. a next step offered after a result. */
  function submitIntent(intent: WorkflowIntent) {
    submit({
      text: buildQuickActionPrompt(findQuickActionForIntent(intent), projectName),
      attachments: [],
    });
  }

  return {
    greeting: buildWorkspaceGreeting(user?.name ?? null, new Date()),
    projectName,
    messages,
    runsById,
    activeRunId,
    isInterpreting,
    isProcessingDocuments,
    documentProgress,
    liveActivity: liveActivity?.events ?? null,
    liveActivityNote: liveActivity?.note ?? null,
    isBusy,
    hasConversation: messages.length > 0,
    thread,
    isStarting,
    activeRunView,
    activeTrackedRun,
    isAwaitingInput,
    answerInProgress,
    nowMs,
    composer,
    projectId,
    projectWorkflows,
    phases,
    workflowSelection,
    submit,
    submitIntent,
    resumeRun: (run: RunReference) => void dispatch(resumeInterruptedRun(run)),
    downloadArtifact,
    cancelWorkflowRun: () => dispatch(cancelActiveWorkflowRun()),
    submitInputAnswers: (answers: QuestionAnswer[]) => dispatch(submitRunInputs(answers)),
    decideApproval: (approval: PendingApproval, decision: ToolCallDecision) =>
      dispatch(decideToolCall(approval, decision)),
    startNewChat: () => dispatch(startNewChat()),
  };
}
