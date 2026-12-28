import { Button } from "../../../components/Button";
import { FormField } from "../../../components/FormField";
import { SelectInput } from "../../../components/SelectInput";
import type { PlanPhase } from "../types";
import styles from "./PhaseWorkflows.module.scss";

const NONE = "";

export interface WorkflowChoice {
  id: string;
  name: string;
  /** The phase it already lives in (a workflow lives in one phase); null: in none. */
  phaseId: string | null;
}

interface PhaseWorkflowsProps {
  phase: PlanPhase;
  choices: readonly WorkflowChoice[];
  isEditable: boolean;
  isSaving: boolean;
  /** Every change is saved at once, as the whole list. */
  onChange: (workflowIds: string[]) => void;
}

/** The workflows of one phase: which, in what order, and which the phase needs completed. */
export function PhaseWorkflows({
  phase,
  choices,
  isEditable,
  isSaving,
  onChange,
}: PhaseWorkflowsProps) {
  const ids = phase.workflows.map(({ workflowId }) => workflowId);
  // A workflow lives in one phase: one already in another phase is not offered (make a copy of it instead).
  const unused = choices.filter(
    (choice) =>
      (choice.phaseId === null || choice.phaseId === phase.id) && !ids.includes(choice.id),
  );

  function move(index: number, step: -1 | 1) {
    const moved = [...ids];
    [moved[index], moved[index + step]] = [moved[index + step], moved[index]];
    onChange(moved);
  }

  return (
    <div className={styles.workflows}>
      <h4 className={styles.title}>Workflows</h4>
      {phase.workflows.length === 0 ? (
        <p className={styles.note}>No workflows in this phase yet.</p>
      ) : (
        <ol className={styles.list} aria-label={`Workflows of ${phase.name}`}>
          {phase.workflows.map((workflow, index) => {
            return (
              <li key={workflow.workflowId} className={styles.row}>
                <span className={styles.name}>{workflow.name}</span>
                {isEditable && (
                  <span className={styles.controls}>
                    <Button
                      size="sm"
                      aria-label={`Move ${workflow.name} up`}
                      disabled={isSaving || index === 0}
                      onClick={() => move(index, -1)}
                    >
                      Up
                    </Button>
                    <Button
                      size="sm"
                      aria-label={`Move ${workflow.name} down`}
                      disabled={isSaving || index === phase.workflows.length - 1}
                      onClick={() => move(index, 1)}
                    >
                      Down
                    </Button>
                    <Button
                      size="sm"
                      aria-label={`Remove ${workflow.name}`}
                      disabled={isSaving}
                      onClick={() => onChange(ids.filter((id) => id !== workflow.workflowId))}
                    >
                      Remove
                    </Button>
                  </span>
                )}
              </li>
            );
          })}
        </ol>
      )}
      {phase.hiddenWorkflowCount > 0 && (
        <p className={styles.note}>
          {`${phase.hiddenWorkflowCount} more, for roles you do not hold.`}
        </p>
      )}
      {isEditable && (
        <FormField
          label="Add a workflow"
          helperText="A workflow lives in one phase. To use one from another phase here, copy it from the Workflows page."
        >
          {(controlProps) => (
            <SelectInput
              {...controlProps}
              disabled={isSaving || unused.length === 0}
              options={[
                {
                  value: NONE,
                  label: unused.length === 0 ? "No other workflows" : "Choose a workflow",
                },
                ...unused.map((choice) => ({ value: choice.id, label: choice.name })),
              ]}
              value={NONE}
              onValueChange={(workflowId) => {
                if (workflowId !== NONE) onChange([...ids, workflowId]);
              }}
            />
          )}
        </FormField>
      )}
    </div>
  );
}
