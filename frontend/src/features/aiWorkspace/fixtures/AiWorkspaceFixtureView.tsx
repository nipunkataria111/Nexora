import { useState, type ReactNode } from "react";
import { AppError } from "../../../errors";
import { useAppDispatch } from "../../../store/hooks";
import { useShellLayout } from "../../../layouts/AppShell/ShellLayoutContext";
import { toastShown } from "../../notifications";
import { WorkspaceScreen } from "../components/WorkspaceScreen/WorkspaceScreen";
import { useChatComposer } from "../hooks/useChatComposer";
import { FIGMA_SCENARIOS, type FigmaScenarioName } from "./figmaReferenceScenarios";
import styles from "./AiWorkspaceFixtureView.module.scss";

const SIMULATED_NOTE = "Simulated run. Not connected to an orchestration engine.";
const NOT_EXECUTED_MESSAGE = "Simulated development scenario: nothing was sent to the platform.";
const SIMULATED_ANSWER_MESSAGE =
  "Simulated development scenario: the answer was not delivered to any agent.";

interface AiWorkspaceFixtureViewProps {
  scenarioName: FigmaScenarioName;
}

/**
 * Development only: shows one Figma reference scenario in the real screen component. It is
 * labelled on screen and its actions never reach the platform; see `figmaReferenceScenarios.ts`.
 */
export function AiWorkspaceFixtureView({ scenarioName }: AiWorkspaceFixtureViewProps) {
  const scenario = FIGMA_SCENARIOS[scenarioName];
  useShellLayout({ isFullBleed: true, hasGlobalSearch: scenario.hasGlobalSearch });
  const dispatch = useAppDispatch();
  const composer = useChatComposer(
    () => {
      dispatch(toastShown(NOT_EXECUTED_MESSAGE, "error"));
    },
    false,
    () => null,
  );

  function showNotExecuted() {
    dispatch(toastShown(NOT_EXECUTED_MESSAGE, "error"));
  }

  const [isControlsOpen, setIsControlsOpen] = useState(false);
  const prototypeControls: ReactNode = scenario.showPrototypeControls ? (
    <details
      className={styles.controls}
      open={isControlsOpen}
      onToggle={(event) => setIsControlsOpen(event.currentTarget.open)}
    >
      <summary className={styles.controlsSummary}>Prototype controls (simulated)</summary>
      <div className={styles.controlsButtons}>
        {["Simulate failure", "Drop connection", "Change source document"].map((label) => (
          <button key={label} type="button" className={styles.control} onClick={showNotExecuted}>
            {label}
          </button>
        ))}
      </div>
    </details>
  ) : null;

  return (
    <>
      <p className={styles.badge} role="note">
        Simulated development scenario · Figma {scenario.frameId}
      </p>
      <WorkspaceScreen
        thread={scenario.thread}
        isBusy={false}
        isStarting={false}
        restartLabel="Restart demo"
        composer={{
          draft: composer.draft,
          attachments: composer.attachments,
          validationMessage: composer.validationMessage,
          isBusy: false,
          replyTo: scenario.replyTo,
          textAreaRef: composer.textAreaRef,
          onChange: composer.handleChange,
          onKeyDown: composer.handleKeyDown,
          onFilesSelected: composer.addFiles,
          onRemoveAttachment: composer.removeAttachment,
          onSubmit: composer.submit,
        }}
        threadHandlers={{
          onSelectIntent: showNotExecuted,
          onRetrySubmit: showNotExecuted,
          onResumeRun: showNotExecuted,
          onDownloadArtifact: showNotExecuted,
          onSubmitAnswers: () =>
            Promise.reject(new AppError("UNKNOWN_ERROR", SIMULATED_ANSWER_MESSAGE)),
          answerInProgress: null,
          onDecideApproval: () =>
            Promise.reject(new AppError("UNKNOWN_ERROR", SIMULATED_ANSWER_MESSAGE)),
          onEditRequirement: showNotExecuted,
          onDownloadCsv: showNotExecuted,
          onViewHistory: showNotExecuted,
          onViewLogs: showNotExecuted,
          onCancelExecution: showNotExecuted,
        }}
        onRestart={showNotExecuted}
        dialogs={null}
        summaryFootnote={SIMULATED_NOTE}
        prototypeControls={prototypeControls}
      />
    </>
  );
}
