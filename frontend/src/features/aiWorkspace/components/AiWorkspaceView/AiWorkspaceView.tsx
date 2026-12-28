import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router";
import { ConfirmDialog } from "../../../../components/ConfirmDialog";
import {
  DEFAULT_SHELL_LAYOUT,
  useShellLayout,
  type ShellLayout,
} from "../../../../layouts/AppShell/ShellLayoutContext";
import { TopBarPortal } from "../../../../layouts/AppShell/TopBarSlot";
import { ROUTE_PATHS } from "../../../../router/routePaths";
import { reportError, toAppError } from "../../../../errors";
import { useAppDispatch } from "../../../../store/hooks";
import { toastShown } from "../../../notifications";
import { useAiWorkspace } from "../../hooks/useAiWorkspace";
import {
  buildRequirementsCsv,
  type RequirementRecord,
  type RequirementsResult,
} from "../../results/requirementsResult";
import { getStepDisplayName } from "../../runView/runViewDisplay";
import { saveTextFile, toFileNameStem } from "../../services/fileDownload";
import { getRequirementsService } from "../../services/requirementsService";
import { describeLandingInvitation } from "../../thread/workspaceCopy";
import type { WorkflowIntent } from "../../types";
import { AgentLogsDialog } from "../AgentLogsDialog/AgentLogsDialog";
import type { ChatComposerProps } from "../ChatComposer/ChatComposer";
import { EditRequirementDialog } from "../EditRequirementDialog/EditRequirementDialog";
import { PhaseControls } from "../PhaseControls/PhaseControls";
import { WorkflowAvailability } from "../WorkflowAvailability/WorkflowAvailability";
import { WorkflowSelector } from "../WorkflowSelector/WorkflowSelector";
import { WorkspaceLanding } from "../WorkspaceLanding/WorkspaceLanding";
import { WorkspaceScreen } from "../WorkspaceScreen/WorkspaceScreen";

// The workflow view manages its own scrolling and adds the search box to the top bar.
const WORKFLOW_VIEW_SHELL_LAYOUT: ShellLayout = { isFullBleed: true, hasGlobalSearch: true };

/**
 * The AI Workspace connected to the platform: the active project, its workflows, the run being
 * followed and the conversation. Everything the screen shows comes from `useAiWorkspace`.
 * It starts as the centred chat box; once a message is sent it becomes the workflow view (the
 * pipeline, the conversation, the chat box docked below it and the Agent Workflow panel).
 */
export function AiWorkspaceView() {
  const dispatch = useAppDispatch();
  const navigate = useNavigate();
  const workspace = useAiWorkspace();
  const { composer, activeRunView, activeTrackedRun } = workspace;
  const [logsStepId, setLogsStepId] = useState<string | null>(null);
  const [isCancelConfirmOpen, setIsCancelConfirmOpen] = useState(false);
  const [editedRequirement, setEditedRequirement] = useState<RequirementRecord | null>(null);

  const isWorkflowView = activeRunView !== null || workspace.hasConversation;
  useShellLayout(isWorkflowView ? WORKFLOW_VIEW_SHELL_LAYOUT : DEFAULT_SHELL_LAYOUT);
  // The chat box is replaced by the docked one when the view changes; keep the cursor in it.
  useEffect(() => {
    if (isWorkflowView) composer.textAreaRef.current?.focus();
  }, [isWorkflowView, composer.textAreaRef]);

  const logsStep = activeRunView?.steps.find((step) => step.id === logsStepId) ?? null;
  const logEntries = useMemo(
    () => activeTrackedRun?.journal.filter((entry) => entry.data.stepId === logsStepId) ?? [],
    [activeTrackedRun, logsStepId],
  );

  function downloadCsv(result: RequirementsResult) {
    saveTextFile(
      `${toFileNameStem(result.title)}.csv`,
      buildRequirementsCsv(result.requirements),
      "text/csv",
    );
  }

  async function saveRequirement(requirement: RequirementRecord) {
    try {
      await getRequirementsService().saveRequirement(
        activeTrackedRun?.reference ?? null,
        requirement,
      );
    } catch (thrownError) {
      reportError(toAppError(thrownError), { action: "aiWorkspace/saveRequirement" });
      throw thrownError;
    }
    dispatch(toastShown(`${requirement.id} was saved.`, "success"));
  }

  const composerProps: ChatComposerProps = {
    draft: composer.draft,
    attachments: composer.attachments,
    validationMessage: composer.validationMessage,
    isBusy: workspace.isBusy && !workspace.isAwaitingInput ? true : composer.isSending,
    isDisabled: workspace.answerInProgress !== null,
    workflowSelector: (
      <WorkflowSelector
        workflows={workspace.phases.workflows}
        value={workspace.workflowSelection.value}
        // A reply to an agent continues its run; there is nothing to choose.
        disabled={workspace.isAwaitingInput || workspace.answerInProgress !== null}
        onChange={workspace.workflowSelection.select}
      />
    ),
    replyTo:
      workspace.isAwaitingInput && activeRunView?.currentStep
        ? getStepDisplayName(activeRunView.currentStep)
        : null,
    textAreaRef: composer.textAreaRef,
    onChange: composer.handleChange,
    onKeyDown: composer.handleKeyDown,
    onFilesSelected: composer.addFiles,
    onRemoveAttachment: composer.removeAttachment,
    onSubmit: composer.submit,
  };

  // The project's phases sit in the top bar, beside the project switcher.
  const phaseBar = (
    <TopBarPortal>
      <PhaseControls
        phases={workspace.phases}
        projectId={workspace.projectId}
        disabled={workspace.isAwaitingInput || workspace.answerInProgress !== null}
      />
    </TopBarPortal>
  );

  if (!isWorkflowView) {
    return (
      <>
        {phaseBar}
        <WorkspaceLanding
          greeting={workspace.greeting}
          invitation={describeLandingInvitation(workspace.projectName)}
          composer={composerProps}
          notice={
            <WorkflowAvailability
              workflowCount={workspace.projectWorkflows.workflows.length}
              inactiveCount={workspace.projectWorkflows.inactiveCount}
              isLoading={workspace.projectWorkflows.isLoading}
              errorMessage={workspace.projectWorkflows.errorMessage}
              onRetry={workspace.projectWorkflows.reload}
            />
          }
        />
      </>
    );
  }

  return (
    <>
      {phaseBar}
      <WorkspaceScreen
        thread={workspace.thread}
        isBusy={workspace.isBusy}
        isStarting={workspace.isStarting}
        composer={composerProps}
        threadHandlers={{
          onSelectIntent: (intent: WorkflowIntent) => workspace.submitIntent(intent),
          onRetrySubmit: workspace.submit,
          onResumeRun: workspace.resumeRun,
          onDownloadArtifact: workspace.downloadArtifact,
          onSubmitAnswers: workspace.submitInputAnswers,
          answerInProgress: workspace.answerInProgress,
          onDecideApproval: workspace.decideApproval,
          onEditRequirement: setEditedRequirement,
          onDownloadCsv: downloadCsv,
          onViewHistory: () => void navigate(ROUTE_PATHS.history),
          onViewLogs: setLogsStepId,
          onCancelExecution: () => setIsCancelConfirmOpen(true),
        }}
        onRestart={workspace.startNewChat}
        dialogs={
          <>
            {logsStep && activeRunView && (
              <AgentLogsDialog
                stepName={getStepDisplayName(logsStep)}
                runDisplayId={activeRunView.displayId}
                entries={logEntries}
                onClose={() => setLogsStepId(null)}
              />
            )}
            {isCancelConfirmOpen && (
              <ConfirmDialog
                title="Cancel this execution?"
                message="The workflow stops and agents that have not started will not run. Work that is already complete is kept."
                confirmLabel="Cancel execution"
                cancelLabel="Keep running"
                closeLabel="Close cancel execution"
                onConfirm={() => {
                  setIsCancelConfirmOpen(false);
                  void workspace.cancelWorkflowRun();
                }}
                onCancel={() => setIsCancelConfirmOpen(false)}
              />
            )}
            {editedRequirement && (
              <EditRequirementDialog
                requirement={editedRequirement}
                onSave={saveRequirement}
                onClose={() => setEditedRequirement(null)}
              />
            )}
          </>
        }
      />
    </>
  );
}
