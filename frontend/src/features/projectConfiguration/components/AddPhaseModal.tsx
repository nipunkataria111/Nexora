import { useState, type FormEvent } from "react";
import { Button } from "../../../components/Button";
import { FormField } from "../../../components/FormField";
import { Modal } from "../../../components/Modal";
import { SelectInput } from "../../../components/SelectInput";
import { TextArea } from "../../../components/TextArea";
import { TextInput } from "../../../components/TextInput";
import {
  PROJECT_DESCRIPTION_MAX_LENGTH,
  PROJECT_NAME_MAX_LENGTH,
} from "../hooks/projectFormValidation";
import type { NewPhase, PlanPhase } from "../types";
import { PhaseRolesField } from "./PhaseRolesField";
import styles from "./PhaseDetails.module.scss";

const AT_THE_END = "";
const FORM_ID = "add-phase-form";

interface AddPhaseModalProps {
  projectId: string;
  phases: readonly PlanPhase[];
  isSaving: boolean;
  onAdd: (phase: NewPhase) => Promise<boolean>;
  onClose: () => void;
}

export function AddPhaseModal({ projectId, phases, isSaving, onAdd, onClose }: AddPhaseModalProps) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [position, setPosition] = useState(AT_THE_END);
  const [roleIds, setRoleIds] = useState<string[]>([]);
  const [nameError, setNameError] = useState<string>();
  const [rolesError, setRolesError] = useState<string>();

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!name.trim()) {
      setNameError("Enter a phase name.");
      return;
    }
    if (roleIds.length === 0) {
      setRolesError("Choose at least one role.");
      return;
    }
    const added = await onAdd({
      name: name.trim(),
      description: description.trim(),
      roleIds,
      ...(position === AT_THE_END ? {} : { position: Number(position) }),
    });
    if (added) onClose();
  }

  return (
    <Modal
      size="sm"
      title="Add phase"
      closeLabel="Close"
      onClose={onClose}
      footerStart={
        <Button onClick={onClose} disabled={isSaving}>
          Cancel
        </Button>
      }
      footerEnd={
        <Button variant="primary" type="submit" form={FORM_ID} isLoading={isSaving}>
          Add phase
        </Button>
      }
    >
      <form
        id={FORM_ID}
        className={styles.form}
        onSubmit={(event) => void submit(event)}
        noValidate
      >
        <FormField label="Phase name" isRequired errorMessage={nameError}>
          {(controlProps) => (
            <TextInput
              {...controlProps}
              maxLength={PROJECT_NAME_MAX_LENGTH}
              value={name}
              onChange={(event) => {
                setName(event.target.value);
                setNameError(undefined);
              }}
            />
          )}
        </FormField>
        <FormField label="Description">
          {(controlProps) => (
            <TextArea
              {...controlProps}
              rows={3}
              maxLength={PROJECT_DESCRIPTION_MAX_LENGTH}
              value={description}
              onChange={(event) => setDescription(event.target.value)}
            />
          )}
        </FormField>
        <PhaseRolesField
          projectId={projectId}
          selectedIds={roleIds}
          errorMessage={rolesError}
          onChange={(selected) => {
            setRoleIds(selected);
            setRolesError(undefined);
          }}
        />
        {phases.length > 0 && (
          <FormField label="Place">
            {(controlProps) => (
              <SelectInput
                {...controlProps}
                options={[
                  { value: AT_THE_END, label: "At the end" },
                  ...phases.map((phase) => ({
                    value: String(phase.position),
                    label: `Before ${phase.name}`,
                  })),
                ]}
                value={position}
                onValueChange={setPosition}
              />
            )}
          </FormField>
        )}
      </form>
    </Modal>
  );
}
