import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { Button } from "../../../../components/Button";
import { FormField } from "../../../../components/FormField";
import { Modal } from "../../../../components/Modal";
import { TextInput } from "../../../../components/TextInput";
import { reportError, toAppError } from "../../../../errors";
import { useDebouncedValue } from "../../../../hooks/useDebouncedValue";
import { checkKnowledgeTitle, DUPLICATE_NAME_MESSAGE } from "../../../knowledge";

/** The backend's limit on a document title. */
const MAX_NAME_LENGTH = 300;

/** As the backend compares titles: spaces collapsed, letter case ignored. */
function nameKey(name: string): string {
  return name.trim().replace(/\s+/g, " ").toLowerCase();
}

interface SaveToKnowledgeDialogProps {
  projectId: string;
  /** The name to start with; without one, the next free `untitled-N` is offered. */
  initialName: string;
  /** A name the save was refused for, because another document has it. */
  refusedName: string;
  isSaving: boolean;
  onSave: (name: string) => void;
  onCancel: () => void;
}

/** A "Save as" dialog: names the document before it is saved to Knowledge. */
export function SaveToKnowledgeDialog({
  projectId,
  initialName,
  refusedName,
  isSaving,
  onSave,
  onCancel,
}: SaveToKnowledgeDialogProps) {
  const [name, setName] = useState(initialName);
  const [isNaming, setIsNaming] = useState(!initialName);
  const [takenName, setTakenName] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const formId = useId();
  const typedName = useDebouncedValue(name, 300);

  useEffect(() => {
    if (initialName) return undefined;
    const controller = new AbortController();
    checkKnowledgeTitle(projectId, "", controller.signal)
      .then(({ suggestion }) => {
        if (!controller.signal.aborted) setName(suggestion);
      })
      // No suggestion is better than one that may already be taken: the person types a name.
      .catch((thrownError) => {
        if (!controller.signal.aborted) {
          reportError(toAppError(thrownError), { action: "checkKnowledgeTitle" });
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setIsNaming(false);
      });
    return () => controller.abort();
  }, [projectId, initialName]);

  useEffect(() => {
    if (!typedName.trim()) return undefined;
    const controller = new AbortController();
    checkKnowledgeTitle(projectId, typedName, controller.signal)
      .then(({ available }) => {
        if (!available && !controller.signal.aborted) setTakenName(typedName);
      })
      // Saving checks the name again, so a failed check here only loses the early warning.
      .catch(() => undefined);
    return () => controller.abort();
  }, [projectId, typedName]);

  const key = nameKey(name);
  const isTaken = key !== "" && [takenName, refusedName].some((taken) => nameKey(taken) === key);

  // Like a browser's Save dialog, the name is focused and selected, so typing replaces it.
  // This runs after the Modal's own effect, which focuses its close button.
  useEffect(() => {
    if (isNaming) return;
    inputRef.current?.focus();
    inputRef.current?.select();
  }, [isNaming, refusedName]);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (key && !isTaken && !isSaving) onSave(name.trim());
  }

  return (
    <Modal
      size="sm"
      title="Save to Knowledge"
      closeLabel="Close save dialog"
      onClose={onCancel}
      footerEnd={
        <>
          <Button onClick={onCancel} disabled={isSaving}>
            Cancel
          </Button>
          <Button
            variant="primary"
            type="submit"
            form={formId}
            isLoading={isSaving}
            disabled={!key || isTaken || isSaving}
          >
            Save
          </Button>
        </>
      }
    >
      <form id={formId} onSubmit={submit}>
        <FormField label="File name" errorMessage={isTaken ? DUPLICATE_NAME_MESSAGE : undefined}>
          {(controlProps) => (
            <TextInput
              {...controlProps}
              ref={inputRef}
              value={name}
              maxLength={MAX_NAME_LENGTH}
              placeholder={isNaming ? "Choosing a name…" : "Enter a file name"}
              disabled={isNaming}
              readOnly={isSaving}
              autoComplete="off"
              onChange={(event) => setName(event.target.value)}
            />
          )}
        </FormField>
      </form>
    </Modal>
  );
}
