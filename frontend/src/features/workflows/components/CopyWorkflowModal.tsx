import { useState } from "react";
import { Button } from "../../../components/Button";
import { FormField } from "../../../components/FormField";
import { Modal } from "../../../components/Modal";
import { SelectInput } from "../../../components/SelectInput";
import { useProjectPhases } from "../../projectConfiguration";
import { useProjectScope } from "../../projects";
import type { WorkflowSummary } from "../types";
import styles from "./CreateWorkflowModal.module.scss";

interface CopyWorkflowModalProps {
  workflow: WorkflowSummary;
  isCopying: boolean;
  onCopy: (phaseId: string) => void;
  onClose: () => void;
}

/** A workflow lives in one phase: to have it in another, a copy of it is made there. */
export function CopyWorkflowModal({
  workflow,
  isCopying,
  onCopy,
  onClose,
}: CopyWorkflowModalProps) {
  const { projectId } = useProjectScope();
  const phases = useProjectPhases(projectId);
  const [chosenId, setChosenId] = useState(workflow.phase?.id ?? "");
  const choices = phases.plan?.phases ?? [];
  const chosen = choices.find((phase) => phase.id === chosenId);

  return (
    <Modal
      size="sm"
      title="Copy workflow"
      subtitle={`A copy of ${workflow.name} is made in the phase you choose and seen by the roles of that phase.`}
      closeLabel="Close"
      onClose={onClose}
      footerEnd={
        <>
          <Button onClick={onClose} disabled={isCopying}>
            Cancel
          </Button>
          <Button
            variant="primary"
            isLoading={isCopying}
            disabled={!chosen}
            onClick={() => onCopy(chosenId)}
          >
            Copy
          </Button>
        </>
      }
    >
      <div className={styles.form}>
        <FormField
          label="Copy to phase"
          isRequired
          helperText={
            phases.isLoading
              ? "Loading phases…"
              : chosen
                ? chosen.roleRestricted
                  ? `Seen by: ${chosen.roles.map((role) => role.name).join(", ")}`
                  : "This phase has no roles yet: everyone who may read workflows sees the copy."
                : undefined
          }
          errorMessage={phases.errorMessage ?? undefined}
        >
          {(controlProps) => (
            <SelectInput
              {...controlProps}
              disabled={choices.length === 0}
              options={[
                { value: "", label: choices.length === 0 ? "No phases" : "Choose a phase" },
                ...choices.map((phase) => ({ value: phase.id, label: phase.name })),
              ]}
              value={chosenId}
              onValueChange={setChosenId}
            />
          )}
        </FormField>
      </div>
    </Modal>
  );
}
