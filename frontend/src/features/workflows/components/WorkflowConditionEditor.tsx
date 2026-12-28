import { Button } from "../../../components/Button";
import { Checkbox } from "../../../components/Checkbox";
import { FormField } from "../../../components/FormField";
import { IconButton } from "../../../components/IconButton";
import { SelectInput } from "../../../components/SelectInput";
import { TextInput } from "../../../components/TextInput";
import { END_BRANCH_TARGET } from "../api/workflowsApi";
import type { WorkflowBranchDraft, WorkflowRouting, WorkflowStepDraft } from "../types";
import styles from "./WorkflowStepEditor.module.scss";

const LABEL_MAX_LENGTH = 64;
const VARIABLE_MAX_LENGTH = 64;

type RoutingMode = WorkflowRouting["mode"];

const ROUTING_MODE_OPTIONS: ReadonlyArray<{ value: RoutingMode; label: string }> = [
  { value: "agent", label: "An agent decides" },
  { value: "variable", label: "A variable's value decides" },
];

interface WorkflowConditionEditorProps {
  step: WorkflowStepDraft;
  /** Every step of the workflow, to pick where a branch leads. */
  steps: readonly WorkflowStepDraft[];
  /** The agent picker of the step editor (agent mode). */
  agentSelect: React.ReactNode;
  /** The system's limit on a loop branch's iterations; null when it is not configured. */
  maxLoopIterations: number | null;
  onRoutingChange: (routing: WorkflowRouting) => void;
  onAddBranch: () => void;
  onUpdateBranch: (branchIndex: number, changes: Partial<WorkflowBranchDraft>) => void;
  onRemoveBranch: (branchIndex: number) => void;
  isLoopBranch: (targetKey: string) => boolean;
}

/**
 * A condition step: who decides (an agent answering with a branch label, or a variable whose value
 * must equal one), and where each answer leads. A branch back to this step or an earlier one
 * repeats part of the workflow, at most the number of times it allows; reaching that number
 * without leaving the loop fails the run.
 */
export function WorkflowConditionEditor({
  step,
  steps,
  agentSelect,
  maxLoopIterations,
  onRoutingChange,
  onAddBranch,
  onUpdateBranch,
  onRemoveBranch,
  isLoopBranch,
}: WorkflowConditionEditorProps) {
  const routing = step.routing ?? { mode: "agent", variable: "" };
  const branches = step.branches ?? [];
  const targetOptions = [
    ...steps
      .filter((candidate) => candidate.type !== "end")
      .map((candidate) => ({
        value: candidate.draftKey,
        label: candidate.title.trim() || "Untitled step",
      })),
    { value: END_BRANCH_TARGET, label: "End of the workflow" },
  ];
  const loopLimitHint =
    maxLoopIterations === null
      ? "Loops can't be published until the system's maximum loop iterations is set."
      : `Up to ${maxLoopIterations}. Reaching it without leaving the loop fails the run.`;

  return (
    <>
      <FormField label="Decided by">
        {(controlProps) => (
          <SelectInput
            {...controlProps}
            options={ROUTING_MODE_OPTIONS}
            value={routing.mode}
            onValueChange={(mode) => onRoutingChange({ ...routing, mode })}
          />
        )}
      </FormField>
      {routing.mode === "agent" ? (
        agentSelect
      ) : (
        <FormField
          label="Variable"
          helperText="The workflow variable (an input, an answer or a step's reply) whose value picks the branch."
        >
          {(controlProps) => (
            <TextInput
              {...controlProps}
              maxLength={VARIABLE_MAX_LENGTH}
              value={routing.variable}
              onChange={(event) => onRoutingChange({ ...routing, variable: event.target.value })}
            />
          )}
        </FormField>
      )}

      <fieldset className={styles.readsFrom}>
        <legend className={styles.readsFromLegend}>Branches</legend>
        <p className={styles.hint}>
          {routing.mode === "agent"
            ? "The agent answers with one of these labels."
            : "The variable's value must equal one of these labels."}{" "}
          The default branch is taken when nothing matches.
        </p>
        {branches.map((branch, branchIndex) => {
          const isLoop = isLoopBranch(branch.targetKey);
          const position = branchIndex + 1;
          return (
            <div
              key={branchIndex}
              className={styles.parallelAgent}
              role="group"
              aria-label={`Branch ${position}`}
            >
              <Checkbox
                label="Default branch"
                checked={branch.isDefault}
                onCheckedChange={(isDefault) => onUpdateBranch(branchIndex, { isDefault })}
              />
              {!branch.isDefault && (
                <FormField label={`Branch ${position} label`} isRequired>
                  {(controlProps) => (
                    <TextInput
                      {...controlProps}
                      maxLength={LABEL_MAX_LENGTH}
                      value={branch.label}
                      onChange={(event) =>
                        onUpdateBranch(branchIndex, { label: event.target.value })
                      }
                    />
                  )}
                </FormField>
              )}
              <FormField label={`Branch ${position} goes to`}>
                {(controlProps) => (
                  <SelectInput
                    {...controlProps}
                    options={targetOptions}
                    value={branch.targetKey}
                    onValueChange={(targetKey) => onUpdateBranch(branchIndex, { targetKey })}
                  />
                )}
              </FormField>
              {isLoop && (
                <FormField
                  label={`Branch ${position} maximum iterations`}
                  isRequired
                  helperText={`This branch goes back: a loop. ${loopLimitHint}`}
                >
                  {(controlProps) => (
                    <TextInput
                      {...controlProps}
                      inputMode="numeric"
                      value={branch.maxIterations}
                      onChange={(event) =>
                        onUpdateBranch(branchIndex, { maxIterations: event.target.value })
                      }
                    />
                  )}
                </FormField>
              )}
              <div className={styles.stepActions}>
                <IconButton
                  icon="trash-danger"
                  label={`Remove branch ${position}`}
                  onClick={() => onRemoveBranch(branchIndex)}
                />
              </div>
            </div>
          );
        })}
        <div className={styles.stepActions}>
          <Button size="sm" leadingIcon="plus" onClick={onAddBranch}>
            Add branch
          </Button>
        </div>
      </fieldset>
    </>
  );
}
