import { useState } from "react";
import { Button } from "../../../components/Button";
import { Checkbox } from "../../../components/Checkbox";
import { FormField } from "../../../components/FormField";
import { IconButton } from "../../../components/IconButton";
import type { RichOption } from "../../../components/OptionSelect";
import { SearchableSelect } from "../../../components/SearchableSelect";
import { SelectInput } from "../../../components/SelectInput";
import { TextInput } from "../../../components/TextInput";
import type { StepMoveDirection } from "../hooks/useWorkflowBuilder";
import { OUTPUT_VARIABLE_MAX_LENGTH } from "../outputVariableRules";
import type {
  WorkflowBranchDraft,
  WorkflowRouting,
  WorkflowStepDraft,
  WorkflowStepType,
} from "../types";
import {
  ADDABLE_STEP_TYPE_OPTIONS,
  canEditOutputVariable,
  canEditPerformer,
  describePerformerField,
  OUTPUT_VARIABLE_LABELS,
  WORKFLOW_STEP_TYPE_DISPLAY,
} from "../workflowLabels";
import { getStepAgentIds, isParallelStep } from "../workflowParallelAgents";
import type { ReadSourceOption } from "../workflowStepReads";
import { WorkflowConditionEditor } from "./WorkflowConditionEditor";
import styles from "./WorkflowStepEditor.module.scss";
import { WorkflowStepTypeChip } from "./WorkflowStepTypeChip";

const STEP_TITLE_MAX_LENGTH = 60;
const STEP_SUBTITLE_MAX_LENGTH = 80;

interface WorkflowStepEditorProps {
  selectedStep: WorkflowStepDraft | null;
  /** Why the selected step's output variable can't be saved, if it can't. */
  outputVariableError?: string;
  onUpdate: (
    draftKey: string,
    changes: Partial<Pick<WorkflowStepDraft, "title" | "subtitle" | "outputVariable">>,
  ) => void;
  canMove: (draftKey: string, direction: StepMoveDirection) => boolean;
  onMove: (draftKey: string, direction: StepMoveDirection) => void;
  onRemove: (draftKey: string) => void;
  onAdd: (stepType: WorkflowStepType) => void;
  /** Concurrent workflows: another agent runs the selected agent step at the same time. */
  canAddParallelAgent: boolean;
  onAddParallelAgent: () => void;
  /** Picks the agent at `agentIndex` (0 for a step with one agent). */
  onChangeAgent: (draftKey: string, agentIndex: number, agentId: string) => void;
  onRemoveParallelAgent: (draftKey: string, agentIndex: number) => void;
  /** Moves one parallel agent into its own step, right after this one. */
  onRunAgentSeparately: (draftKey: string, agentIndex: number) => void;
  workflowTypeOptions: ReadonlyArray<{ value: string; label: string }>;
  workflowTypeId: string;
  workflowTypeDescription: string;
  isConcurrent: boolean;
  onWorkflowTypeChange: (workflowTypeId: string) => void;
  /** The active project's agents, to pick an agent step's agents. */
  agentOptions: readonly RichOption[];
  isLoadingAgents: boolean;
  agentsErrorMessage: string | null;
  /** "Reads from" of the selected agent step; null for other steps. */
  stepReads?: {
    options: readonly ReadSourceOption[];
    selectedIds: readonly string[];
    fallbackIds: readonly string[];
  } | null;
  onChangeReads?: (draftKey: string, sourceIds: string[]) => void;
  /** Agent names by id, to name the steps a step can read from. */
  agentNamesById?: ReadonlyMap<string, string>;
  /** Condition steps: every step (branch targets), and editing their routing and branches. */
  steps?: readonly WorkflowStepDraft[];
  maxLoopIterations?: number | null;
  onRoutingChange?: (draftKey: string, routing: WorkflowRouting) => void;
  onAddBranch?: (draftKey: string) => void;
  onUpdateBranch?: (
    draftKey: string,
    branchIndex: number,
    changes: Partial<WorkflowBranchDraft>,
  ) => void;
  onRemoveBranch?: (draftKey: string, branchIndex: number) => void;
  isLoopBranch?: (draftKey: string, targetKey: string) => boolean;
}

/**
 * The project's agents a step can still pick: not ones its other agents already use, plus the
 * current one if it's no longer listed.
 */
function buildAgentOptions(
  agentOptions: readonly RichOption[],
  agentId: string,
  otherAgentIds: readonly string[],
) {
  const availableOptions = agentOptions.filter((option) => !otherAgentIds.includes(option.value));
  return agentId && !agentOptions.some((option) => option.value === agentId)
    ? [{ value: agentId, label: agentId, description: "Not in this project" }, ...availableOptions]
    : availableOptions;
}

// TODO(design): edit mode has no Figma frame yet; this panel reuses the standard form controls.
/** Edit-mode side panel: rename, reorder or remove the selected step, or add a new one. */
export function WorkflowStepEditor({
  selectedStep,
  outputVariableError,
  onUpdate,
  canMove,
  onMove,
  onRemove,
  onAdd,
  canAddParallelAgent,
  onAddParallelAgent,
  onChangeAgent,
  onRemoveParallelAgent,
  onRunAgentSeparately,
  workflowTypeOptions,
  workflowTypeId,
  workflowTypeDescription,
  isConcurrent,
  onWorkflowTypeChange,
  agentOptions,
  isLoadingAgents,
  agentsErrorMessage,
  stepReads = null,
  onChangeReads,
  agentNamesById = new Map<string, string>(),
  steps = [],
  maxLoopIterations = null,
  onRoutingChange,
  onAddBranch,
  onUpdateBranch,
  onRemoveBranch,
  isLoopBranch,
}: WorkflowStepEditorProps) {
  const [newStepType, setNewStepType] = useState<WorkflowStepType>("agent");
  const isFixedStep = selectedStep ? WORKFLOW_STEP_TYPE_DISPLAY[selectedStep.type].isFixed : false;
  const isAgentStep = selectedStep?.type === "agent";
  const isParallel = selectedStep ? isParallelStep(selectedStep) : false;
  const agentIds = selectedStep ? getStepAgentIds(selectedStep) : [];
  const agentsHelperText = agentsErrorMessage
    ? `Couldn't load agents: ${agentsErrorMessage}`
    : undefined;

  function renderAgentSelect(draftKey: string, agentIndex: number) {
    const agentId = agentIds[agentIndex];
    return (
      <FormField
        label={isParallel ? `Agent ${agentIndex + 1}` : "Select an agent"}
        helperText={isParallel ? undefined : (agentsHelperText ?? describePerformerField("agent"))}
      >
        {(controlProps) => (
          // The step stores agent ids; agents are picked by name.
          <SearchableSelect
            {...controlProps}
            options={buildAgentOptions(
              agentOptions,
              agentId,
              agentIds.filter((_, index) => index !== agentIndex),
            )}
            value={agentId}
            placeholder="Search agents"
            emptyMessage={isLoadingAgents ? "Loading agents…" : "No agents in this project yet."}
            onValueChange={(nextAgentId) => onChangeAgent(draftKey, agentIndex, nextAgentId)}
          />
        )}
      </FormField>
    );
  }

  function nameOption(option: ReadSourceOption): string {
    const agentName = option.performerId
      ? (agentNamesById.get(option.performerId) ?? option.performerId)
      : "";
    return agentName ? `${option.stepTitle} · ${agentName}` : option.stepTitle;
  }

  function renderReadsFrom(draftKey: string) {
    if (!stepReads) return null;
    const { options, selectedIds, fallbackIds } = stepReads;
    const fallbackNames = options
      .filter((option) => fallbackIds.includes(option.id))
      .map(nameOption)
      .join(", ");
    const hint =
      options.length === 0
        ? "No earlier step produces a reply: this step receives the run's instruction only."
        : selectedIds.length === 0
          ? `Nothing selected: this step reads the step before it (${fallbackNames}).`
          : "This step receives the replies of the steps selected here, with the run's instruction.";
    return (
      <fieldset className={styles.readsFrom}>
        <legend className={styles.readsFromLegend}>Reads from</legend>
        <p className={styles.hint}>{hint}</p>
        {options.map((option) => (
          <Checkbox
            key={option.id}
            label={nameOption(option)}
            description={option.agentId ? "One agent of a parallel step" : undefined}
            checked={selectedIds.includes(option.id)}
            onCheckedChange={(isChecked) =>
              onChangeReads?.(
                draftKey,
                isChecked
                  ? options
                      .filter(
                        (candidate) =>
                          candidate.id === option.id || selectedIds.includes(candidate.id),
                      )
                      .map((candidate) => candidate.id)
                  : selectedIds.filter((id) => id !== option.id),
              )
            }
          />
        ))}
      </fieldset>
    );
  }

  return (
    <aside className={styles.editor} aria-label="Edit steps">
      <div className={styles.section}>
        <FormField
          label="Workflow type"
          helperText={
            isConcurrent
              ? "Select an agent step, then Add parallel agent to run agents at the same time."
              : workflowTypeDescription || undefined
          }
        >
          {(controlProps) => (
            <SelectInput
              {...controlProps}
              // The saved type stays selectable while the types are loading.
              options={
                workflowTypeOptions.some((option) => option.value === workflowTypeId)
                  ? workflowTypeOptions
                  : [{ value: workflowTypeId, label: "Loading types…" }, ...workflowTypeOptions]
              }
              value={workflowTypeId}
              onValueChange={onWorkflowTypeChange}
            />
          )}
        </FormField>
      </div>

      {selectedStep ? (
        <div className={styles.section}>
          <div className={styles.sectionHeader}>
            <h3 className={styles.sectionTitle}>Selected step</h3>
            <WorkflowStepTypeChip stepType={selectedStep.type} />
          </div>
          <FormField label="Step name" isRequired>
            {(controlProps) => (
              <TextInput
                {...controlProps}
                maxLength={STEP_TITLE_MAX_LENGTH}
                value={selectedStep.title}
                onChange={(event) => onUpdate(selectedStep.draftKey, { title: event.target.value })}
              />
            )}
          </FormField>

          {isAgentStep && isParallel ? (
            <div
              className={styles.parallelActions}
              role="group"
              aria-label="Agents running in parallel"
            >
              <p className={styles.hint}>
                {agentIds.length} agents run this step at the same time and share its name.
              </p>
              {agentsHelperText && <p className={styles.hint}>{agentsHelperText}</p>}
              {agentIds.map((agentId, agentIndex) => (
                // Agents can repeat while unpicked (""), so the position is the key.
                <div key={agentIndex} className={styles.parallelAgent}>
                  {renderAgentSelect(selectedStep.draftKey, agentIndex)}
                  <div className={styles.stepActions}>
                    <Button
                      size="sm"
                      leadingIcon="arrow-right"
                      aria-label={`Run separately (Agent ${agentIndex + 1})`}
                      disabled={!agentId}
                      onClick={() => onRunAgentSeparately(selectedStep.draftKey, agentIndex)}
                    >
                      Run separately
                    </Button>
                    <IconButton
                      icon="trash-danger"
                      label={`Remove agent ${agentIndex + 1}`}
                      onClick={() => onRemoveParallelAgent(selectedStep.draftKey, agentIndex)}
                    />
                  </div>
                </div>
              ))}
            </div>
          ) : isAgentStep ? (
            renderAgentSelect(selectedStep.draftKey, 0)
          ) : selectedStep.type === "condition" ? (
            <WorkflowConditionEditor
              step={selectedStep}
              steps={steps}
              agentSelect={renderAgentSelect(selectedStep.draftKey, 0)}
              maxLoopIterations={maxLoopIterations}
              onRoutingChange={(routing) => onRoutingChange?.(selectedStep.draftKey, routing)}
              onAddBranch={() => onAddBranch?.(selectedStep.draftKey)}
              onUpdateBranch={(index, changes) =>
                onUpdateBranch?.(selectedStep.draftKey, index, changes)
              }
              onRemoveBranch={(index) => onRemoveBranch?.(selectedStep.draftKey, index)}
              isLoopBranch={(targetKey) =>
                isLoopBranch?.(selectedStep.draftKey, targetKey) ?? false
              }
            />
          ) : (
            <FormField label="Performed by" helperText={describePerformerField(selectedStep.type)}>
              {(controlProps) => (
                <TextInput
                  {...controlProps}
                  disabled={!canEditPerformer(selectedStep.type)}
                  maxLength={STEP_SUBTITLE_MAX_LENGTH}
                  value={selectedStep.subtitle}
                  onChange={(event) =>
                    onUpdate(selectedStep.draftKey, { subtitle: event.target.value })
                  }
                />
              )}
            </FormField>
          )}

          {isAgentStep && renderReadsFrom(selectedStep.draftKey)}

          {canEditOutputVariable(selectedStep.type) && (
            <FormField
              label={OUTPUT_VARIABLE_LABELS.label}
              helperText={OUTPUT_VARIABLE_LABELS.helperText}
              errorMessage={outputVariableError}
            >
              {(controlProps) => (
                <TextInput
                  {...controlProps}
                  maxLength={OUTPUT_VARIABLE_MAX_LENGTH}
                  value={selectedStep.outputVariable}
                  onChange={(event) =>
                    onUpdate(selectedStep.draftKey, { outputVariable: event.target.value })
                  }
                />
              )}
            </FormField>
          )}

          {canAddParallelAgent && (
            <div className={styles.parallelRun} role="group" aria-label="Parallel run">
              <p className={styles.hint}>
                Add parallel agent runs another agent in this step at the same time.
              </p>
              <div className={styles.stepActions}>
                <Button size="sm" leadingIcon="plus" onClick={onAddParallelAgent}>
                  Add parallel agent
                </Button>
              </div>
            </div>
          )}

          {isFixedStep ? (
            <p className={styles.hint}>
              {selectedStep.type === "trigger" ? "Trigger" : "End"} steps can be renamed but always
              stay {selectedStep.type === "trigger" ? "first" : "last"}.
            </p>
          ) : (
            <div className={styles.stepActions}>
              <Button
                size="sm"
                leadingIcon="arrow-left"
                disabled={!canMove(selectedStep.draftKey, "earlier")}
                onClick={() => onMove(selectedStep.draftKey, "earlier")}
              >
                Move earlier
              </Button>
              <Button
                size="sm"
                leadingIcon="arrow-right"
                disabled={!canMove(selectedStep.draftKey, "later")}
                onClick={() => onMove(selectedStep.draftKey, "later")}
              >
                Move later
              </Button>
              <Button
                size="sm"
                variant="danger"
                leadingIcon="trash-danger"
                onClick={() => onRemove(selectedStep.draftKey)}
              >
                Remove step
              </Button>
            </div>
          )}
        </div>
      ) : (
        <p className={styles.hint}>Select a step on the canvas to rename, move or remove it.</p>
      )}

      <div className={styles.section}>
        <h3 className={styles.sectionTitle}>Add a step</h3>
        <div className={styles.addRow}>
          <SelectInput
            aria-label="Step type"
            options={ADDABLE_STEP_TYPE_OPTIONS}
            value={newStepType}
            onValueChange={setNewStepType}
          />
          <Button size="sm" leadingIcon="plus" onClick={() => onAdd(newStepType)}>
            Add
          </Button>
        </div>
        <p className={styles.hint}>
          {selectedStep && selectedStep.type !== "end"
            ? "Added after the selected step."
            : "Added just before End."}
        </p>
      </div>
    </aside>
  );
}
