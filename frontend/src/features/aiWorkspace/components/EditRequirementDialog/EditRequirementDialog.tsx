import { useState, type FormEvent } from "react";
import { Button } from "../../../../components/Button";
import { FormField } from "../../../../components/FormField";
import { Modal } from "../../../../components/Modal";
import { StatusMessage } from "../../../../components/StatusMessage";
import { TextArea } from "../../../../components/TextArea";
import { TextInput } from "../../../../components/TextInput";
import { toAppError } from "../../../../errors";
import type { RequirementRecord } from "../../results/requirementsResult";
import styles from "./EditRequirementDialog.module.scss";

interface EditRequirementDialogProps {
  requirement: RequirementRecord;
  /**
   * Saves the edited record. It must reject when the backend did not accept the change: the
   * dialog then says why and the displayed result stays as it was.
   */
  onSave: (requirement: RequirementRecord) => Promise<void>;
  onClose: () => void;
}

export const REQUIREMENT_TEXT_REQUIRED = "Describe the requirement.";

/** Edits one record of a structured result. A change counts as saved only once `onSave` resolves. */
export function EditRequirementDialog({
  requirement,
  onSave,
  onClose,
}: EditRequirementDialogProps) {
  const [text, setText] = useState(requirement.text);
  const [priority, setPriority] = useState(requirement.priority);
  const [textError, setTextError] = useState<string | undefined>();
  const [saveError, setSaveError] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState(false);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmedText = text.trim();
    if (!trimmedText) {
      setTextError(REQUIREMENT_TEXT_REQUIRED);
      return;
    }
    setIsSaving(true);
    setSaveError(null);
    try {
      await onSave({ ...requirement, text: trimmedText, priority: priority.trim() });
      onClose();
    } catch (thrownError) {
      setSaveError(toAppError(thrownError).message);
    } finally {
      setIsSaving(false);
    }
  }

  const formId = `edit-${requirement.id}`;
  return (
    <Modal
      size="sm"
      title={`Edit ${requirement.id}`}
      closeLabel="Close edit requirement"
      onClose={onClose}
      footerStart={
        <Button variant="secondary" onClick={onClose} disabled={isSaving}>
          Cancel
        </Button>
      }
      footerEnd={
        <Button type="submit" form={formId} variant="primary" isLoading={isSaving}>
          Save changes
        </Button>
      }
    >
      <form id={formId} className={styles.form} onSubmit={handleSubmit} noValidate>
        <FormField label="Requirement" isRequired errorMessage={textError}>
          {(controlProps) => (
            <TextArea
              {...controlProps}
              rows={4}
              value={text}
              onChange={(event) => {
                setText(event.target.value);
                setTextError(undefined);
              }}
            />
          )}
        </FormField>
        <FormField label="Priority">
          {(controlProps) => (
            <TextInput
              {...controlProps}
              value={priority}
              onChange={(event) => setPriority(event.target.value)}
            />
          )}
        </FormField>
        {saveError && <StatusMessage tone="error" message={saveError} />}
      </form>
    </Modal>
  );
}
