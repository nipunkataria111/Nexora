import { requireAction, useActionAccess } from "../../../authorization";
import { Badge } from "../../../components/Badge";
import { Button } from "../../../components/Button";
import { Icon } from "../../../components/Icon";
import { useMemo } from "react";
import { readStepAgentNames } from "../api/workflowsApi";
import { useStepAgentOptions } from "../hooks/useStepAgentOptions";
import { useWorkflowBuilder } from "../hooks/useWorkflowBuilder";
import type { WorkflowDetail } from "../types";
import { RUN_STATE_DISPLAY } from "../workflowLabels";
import { isParallelStep } from "../workflowParallelAgents";
import { AgentTeamDiagram } from "./AgentTeamDiagram";
import styles from "./WorkflowBuilderTab.module.scss";
import { WorkflowOrchestrationEditor } from "./WorkflowOrchestrationEditor";
import { WorkflowStepCard } from "./WorkflowStepCard";
import { WorkflowStepEditor } from "./WorkflowStepEditor";

interface WorkflowBuilderTabProps {
  workflow: WorkflowDetail;
  /** A just-created workflow opens ready to edit. */
  startInEditMode?: boolean;
  /** The type picked when it was created (a new workflow has no steps to say it yet). */
  initialTypeId?: string;
}

export function WorkflowBuilderTab({
  workflow,
  startInEditMode = false,
  initialTypeId = "",
}: WorkflowBuilderTabProps) {
  const builder = useWorkflowBuilder(workflow, { startInEditMode, initialTypeId });
  // Agents are needed to pick performers (edit mode) and to name an agent team's members.
  const stepAgents = useStepAgentOptions(builder.isEditMode || builder.isOrchestration);
  // Names the saved steps carry, then the loaded agents' (current) names over them.
  const agentNamesById = useMemo(
    () =>
      new Map([
        ...readStepAgentNames(workflow.backendDefinition.stepsById),
        ...stepAgents.agentNamesById,
      ]),
    [workflow.backendDefinition.stepsById, stepAgents.agentNamesById],
  );
  const runStateDisplay = RUN_STATE_DISPLAY[builder.runState];
  // Editing needs the update action; saving an active workflow publishes it too, which needs the publish action.
  const updateAccess = useActionAccess(requireAction("workflow.update"));
  const publishAccess = useActionAccess(requireAction("workflow.publish"));
  const saveBlocked = workflow.status === "active" && !publishAccess.isAllowed;
  const isBusy = builder.isSaving || builder.isValidating || builder.isDryRunning;
  const stepTitlesByKey = new Map(builder.steps.map((step) => [step.draftKey, step.title]));

  return (
    <div className={styles.builder}>
      <div className={styles.toolbar}>
        <p className={styles.runState}>
          <span className={styles.runStateLabel}>Run state</span>
          <span aria-live="polite">
            <Badge tone={runStateDisplay.tone} icon={runStateDisplay.icon}>
              {runStateDisplay.label}
            </Badge>
          </span>
        </p>
        <div className={styles.actions}>
          <Button
            leadingIcon="pencil"
            aria-pressed={builder.isEditMode}
            onClick={builder.toggleEditMode}
            {...(builder.isEditMode ? {} : updateAccess.buttonProps)}
          >
            {builder.isEditMode ? "Done editing" : "Edit mode"}
          </Button>
          <Button
            leadingIcon="shield-check"
            isLoading={builder.isValidating}
            disabled={isBusy}
            onClick={builder.validate}
          >
            Validate
          </Button>
          {/* A dry run: the backend plans the run without executing any step. */}
          <Button
            leadingIcon="flask"
            isLoading={builder.isDryRunning}
            disabled={isBusy}
            onClick={builder.dryRun}
          >
            Test run
          </Button>
          <Button
            variant="primary"
            leadingIcon="save"
            isLoading={builder.isSaving}
            disabled={!builder.isDirty || isBusy || !updateAccess.isAllowed || saveBlocked}
            title={
              saveBlocked
                ? "Saving an active workflow publishes it, which you don't have permission to do."
                : undefined
            }
            onClick={builder.save}
          >
            Save
          </Button>
          <Button
            variant="ghost"
            leadingIcon="undo"
            disabled={!builder.isDirty || isBusy}
            onClick={builder.discardChanges}
          >
            Discard changes
          </Button>
        </div>
      </div>

      {builder.validationWarnings.length > 0 && (
        <div className={styles.issues} role="status">
          <p className={styles.issuesTitle}>Allowed, but check these:</p>
          <ul className={styles.issueList}>
            {builder.validationWarnings.map((warning) => (
              <li key={warning.message}>{warning.message}</li>
            ))}
          </ul>
        </div>
      )}

      {builder.validationIssues.length > 0 && (
        <div className={styles.issues} role="alert">
          <p className={styles.issuesTitle}>Fix these before running or publishing:</p>
          <ul className={styles.issueList}>
            {builder.validationIssues.map((issue) => {
              const stepTitle = issue.stepDraftKey
                ? stepTitlesByKey.get(issue.stepDraftKey)
                : undefined;
              return (
                <li key={`${issue.stepDraftKey ?? "workflow"}-${issue.message}`}>
                  {stepTitle ? `${stepTitle}: ${issue.message}` : issue.message}
                </li>
              );
            })}
          </ul>
        </div>
      )}

      <div className={styles.workspace}>
        {builder.isOrchestration && builder.draftType ? (
          <div className={styles.canvas}>
            <AgentTeamDiagram
              title={builder.draftType.name}
              description={builder.draftType.description}
              settings={builder.orchestration}
              roles={builder.draftType.roles}
              limits={builder.draftType.limits}
              nameOf={(agentId) =>
                agentNamesById.get(agentId) ??
                (!agentId
                  ? "No agent yet"
                  : stepAgents.isLoading
                    ? "Loading agent…"
                    : "Agent not in this project")
              }
            />
          </div>
        ) : (
          <div className={styles.canvas}>
            <ol className={styles.steps} aria-label="Workflow steps">
              {builder.steps.map((step) => {
                const cardProps = {
                  step,
                  runState: builder.stepRunStates[step.draftKey] ?? "pending",
                  hasIssue: builder.issueStepKeys.has(step.draftKey),
                  isSelectable: builder.isEditMode,
                  isSelected: builder.selectedStep?.draftKey === step.draftKey,
                  onSelect: () => builder.selectStep(step.draftKey),
                };
                return (
                  <li key={step.draftKey} className={styles.stepItem}>
                    {isParallelStep(step) ? (
                      // One step, its agents stacked: they run at the same time, then join.
                      <div
                        className={styles.parallelStage}
                        role="group"
                        aria-label={`${step.title || "Untitled step"}: ${step.parallelAgentIds.length} agents in parallel`}
                      >
                        <span className={styles.parallelTitle}>
                          {step.title || "Untitled step"}
                        </span>
                        <span className={styles.parallelLabel}>
                          <Icon name="nav-workflows" size="xs" />
                          {step.parallelAgentIds.length} agents in parallel
                        </span>
                        <div className={styles.parallelAgents}>
                          {step.parallelAgentIds.map((agentId, agentIndex) => (
                            <WorkflowStepCard
                              // Unpicked agents ("") can repeat, so the position is the key.
                              key={agentIndex}
                              {...cardProps}
                              // Agent steps store agent ids; names show once agents are loaded.
                              titleLabel={
                                agentNamesById.get(agentId) ?? (agentId || "No agent yet")
                              }
                              performerLabel={`Parallel agent ${agentIndex + 1}`}
                            />
                          ))}
                        </div>
                      </div>
                    ) : (
                      <WorkflowStepCard
                        {...cardProps}
                        performerLabel={
                          step.type === "agent" ? agentNamesById.get(step.subtitle) : undefined
                        }
                      />
                    )}
                    <span className={styles.connector} aria-hidden="true" />
                  </li>
                );
              })}
            </ol>
          </div>
        )}

        {builder.isEditMode && builder.isOrchestration && builder.draftType && (
          <WorkflowOrchestrationEditor
            workflowType={builder.draftType}
            settings={builder.orchestration}
            onChange={builder.editOrchestration}
            workflowTypeOptions={builder.workflowTypeOptions}
            onWorkflowTypeChange={builder.changeWorkflowType}
            agentOptions={stepAgents.agentOptions}
            agentNamesById={agentNamesById}
            isLoadingAgents={stepAgents.isLoading}
            agentsErrorMessage={stepAgents.errorMessage}
          />
        )}

        {builder.isEditMode && !builder.isOrchestration && (
          <WorkflowStepEditor
            selectedStep={builder.selectedStep}
            outputVariableError={builder.selectedOutputVariableError}
            onUpdate={builder.updateStep}
            canMove={builder.canMoveStep}
            onMove={builder.moveStep}
            onRemove={builder.removeStep}
            onAdd={builder.addStep}
            canAddParallelAgent={builder.canAddParallelAgent}
            onAddParallelAgent={builder.addParallelAgent}
            onChangeAgent={builder.changeStepAgent}
            onRemoveParallelAgent={builder.removeParallelAgent}
            onRunAgentSeparately={builder.runAgentSeparately}
            workflowTypeOptions={builder.workflowTypeOptions}
            workflowTypeId={builder.draftTypeId}
            workflowTypeDescription={builder.draftType?.description ?? ""}
            isConcurrent={builder.isConcurrent}
            onWorkflowTypeChange={builder.changeWorkflowType}
            agentOptions={stepAgents.agentOptions}
            isLoadingAgents={stepAgents.isLoading}
            agentsErrorMessage={stepAgents.errorMessage}
            stepReads={builder.selectedStepReads}
            onChangeReads={builder.setStepReads}
            agentNamesById={agentNamesById}
            steps={builder.steps}
            maxLoopIterations={builder.draftType?.loopIterations?.max ?? null}
            onRoutingChange={builder.setStepRouting}
            onAddBranch={builder.addBranch}
            onUpdateBranch={builder.updateBranch}
            onRemoveBranch={builder.removeBranch}
            isLoopBranch={builder.isLoopBranch}
          />
        )}
      </div>
    </div>
  );
}
