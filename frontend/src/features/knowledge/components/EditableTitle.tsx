import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { TextInput } from "../../../components/TextInput";
import { reportError, toAppError } from "../../../errors";
import { isDuplicateTitleError } from "../api/knowledgeApi";
import { DUPLICATE_NAME_MESSAGE, EMPTY_NAME_MESSAGE } from "../knowledgeLabels";
import styles from "./EditableTitle.module.scss";

/** The backend's limit on a document title. */
const MAX_TITLE_LENGTH = 300;

interface EditableTitleProps {
  title: string;
  /** Saves the new title; a rejection is shown under the input, which stays open. */
  onRename: (title: string) => Promise<void>;
}

/**
 * A document's title, renamed in place: double-click (or Enter or F2 on it) to edit, Enter or
 * leaving the input to save, Escape to cancel.
 */
export function EditableTitle({ title, onRename }: EditableTitleProps) {
  /** The text being typed; null while the title is only shown. */
  const [draft, setDraft] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState("");
  const [isSaving, setIsSaving] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const titleRef = useRef<HTMLButtonElement>(null);
  const inFlight = useRef(false);
  const refocusTitle = useRef(false);
  const errorId = useId();
  const isEditing = draft !== null;

  useEffect(() => {
    if (isEditing) {
      inputRef.current?.select();
      inputRef.current?.focus();
    } else if (refocusTitle.current) {
      refocusTitle.current = false;
      titleRef.current?.focus();
    }
  }, [isEditing]);

  function startEditing() {
    setErrorMessage("");
    setDraft(title);
  }

  function stopEditing() {
    setErrorMessage("");
    setDraft(null);
  }

  async function save() {
    if (draft === null || inFlight.current) return; // Enter followed by blur is one request
    const name = draft.trim();
    if (name === title) return stopEditing();
    if (!name) return setErrorMessage(EMPTY_NAME_MESSAGE);
    inFlight.current = true;
    setIsSaving(true);
    try {
      await onRename(name);
      // Only Enter leaves the focus here; after a click elsewhere it stays where the person went.
      refocusTitle.current = document.activeElement === inputRef.current;
      stopEditing();
    } catch (thrownError) {
      if (isDuplicateTitleError(thrownError)) {
        setErrorMessage(DUPLICATE_NAME_MESSAGE);
      } else {
        const appError = toAppError(thrownError);
        reportError(appError, { action: "renameKnowledgeDocument" });
        setErrorMessage(appError.message);
      }
    } finally {
      inFlight.current = false;
      setIsSaving(false);
    }
  }

  function handleKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Enter") {
      event.preventDefault();
      void save();
    } else if (event.key === "Escape" && !inFlight.current) {
      event.preventDefault();
      refocusTitle.current = true;
      stopEditing();
    }
  }

  if (draft === null) {
    return (
      <button
        ref={titleRef}
        type="button"
        className={styles.title}
        title="Double-click to rename"
        onDoubleClick={startEditing}
        onKeyDown={(event) => {
          if (event.key !== "Enter" && event.key !== "F2") return;
          event.preventDefault();
          startEditing();
        }}
      >
        {title}
      </button>
    );
  }

  return (
    <>
      <TextInput
        ref={inputRef}
        aria-label={`New name for ${title}`}
        aria-invalid={errorMessage ? true : undefined}
        aria-describedby={errorMessage ? errorId : undefined}
        value={draft}
        maxLength={MAX_TITLE_LENGTH}
        readOnly={isSaving}
        autoComplete="off"
        onChange={(event) => {
          setDraft(event.target.value);
          setErrorMessage("");
        }}
        onKeyDown={handleKeyDown}
        // A refused name is not sent again just because the input was left once more.
        onBlur={() => {
          if (!errorMessage) void save();
        }}
      />
      {errorMessage && (
        <span id={errorId} className={styles.error} role="alert">
          {errorMessage}
        </span>
      )}
    </>
  );
}
