import {
  useId,
  useRef,
  type ChangeEvent,
  type FormEvent,
  type KeyboardEvent,
  type ReactNode,
  type RefObject,
} from "react";
import { Button } from "../../../../components/Button";
import { Icon } from "../../../../components/Icon";
import { ACCEPT_ATTRIBUTE } from "../../attachmentRules";
import { MAX_MESSAGE_LENGTH } from "../../hooks/useChatComposer";
import {
  COMPOSER_LABEL,
  COMPOSER_PLACEHOLDER,
  REPLY_PLACEHOLDER,
} from "../../thread/workspaceCopy";
import type { ChatAttachment } from "../../types";
import { FileAttachment } from "../FileAttachment/FileAttachment";
import styles from "./ChatComposer.module.scss";

export interface ChatComposerProps {
  draft: string;
  attachments: readonly ChatAttachment[];
  validationMessage: string | null;
  isBusy: boolean;
  /** Nothing can be typed, attached or sent, e.g. while an answer to an agent is being sent. */
  isDisabled?: boolean;
  /** Shown in the toolbar: what the message will run. */
  workflowSelector?: ReactNode;
  /** The agent an answer is addressed to; switches the box to reply mode. */
  replyTo: string | null;
  textAreaRef: RefObject<HTMLTextAreaElement | null>;
  onChange: (event: ChangeEvent<HTMLTextAreaElement>) => void;
  onKeyDown: (event: KeyboardEvent<HTMLTextAreaElement>) => void;
  onFilesSelected: (files: File[]) => void;
  onRemoveAttachment: (attachmentId: string) => void;
  onSubmit: () => void;
}

/**
 * The chat input: message, attached files with previews, the workflow selector and send. It looks
 * the same before and after a run starts; the project and its phase are chosen in the top bar. While an agent waits
 * for an answer it shows who is being replied to.
 */
export function ChatComposer({
  draft,
  attachments,
  validationMessage,
  isBusy,
  isDisabled = false,
  workflowSelector,
  replyTo,
  textAreaRef,
  onChange,
  onKeyDown,
  onFilesSelected,
  onRemoveAttachment,
  onSubmit,
}: ChatComposerProps) {
  const inputId = useId();
  const messageId = useId();
  const fileInputRef = useRef<HTMLInputElement>(null);

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    onSubmit();
  }

  function handleFilesChosen(event: ChangeEvent<HTMLInputElement>) {
    onFilesSelected(Array.from(event.target.files ?? []));
    // Clearing the value lets the same file be chosen again after it is removed.
    event.target.value = "";
  }

  return (
    <form className={styles.composer} onSubmit={handleSubmit} noValidate>
      <div className={styles.frame}>
        {replyTo && (
          <div className={styles.replyBanner}>
            <Icon name="corner-down-right" size="sm" />
            <span>Replying to</span>
            <span className={styles.replyTarget}>{replyTo}</span>
          </div>
        )}
        {attachments.length > 0 && (
          <ul className={styles.attachments} aria-label="Attached files">
            {attachments.map((attachment) => (
              <li key={attachment.id}>
                <FileAttachment
                  attachment={attachment}
                  onRemove={isDisabled ? undefined : () => onRemoveAttachment(attachment.id)}
                />
              </li>
            ))}
          </ul>
        )}
        <label htmlFor={inputId} className={styles.label}>
          {COMPOSER_LABEL}
        </label>
        <textarea
          id={inputId}
          ref={textAreaRef}
          className={styles.textArea}
          rows={1}
          maxLength={MAX_MESSAGE_LENGTH}
          value={draft}
          disabled={isDisabled}
          placeholder={replyTo ? REPLY_PLACEHOLDER : COMPOSER_PLACEHOLDER}
          aria-invalid={validationMessage ? true : undefined}
          aria-describedby={validationMessage ? messageId : undefined}
          onChange={onChange}
          onKeyDown={onKeyDown}
        />
        <div className={styles.toolbar}>
          <div className={styles.tools}>
            <input
              ref={fileInputRef}
              type="file"
              multiple
              accept={ACCEPT_ATTRIBUTE}
              className={styles.fileInput}
              tabIndex={-1}
              aria-hidden="true"
              onChange={handleFilesChosen}
            />
            <button
              type="button"
              className={styles.toolButton}
              aria-label="Attach files"
              title="Attach files"
              disabled={isDisabled}
              onClick={() => fileInputRef.current?.click()}
            >
              <Icon name="attach" size="lg" />
            </button>
            {workflowSelector && <div className={styles.workflowSlot}>{workflowSelector}</div>}
          </div>
          <Button
            type="submit"
            variant="primary"
            size="sm"
            leadingIcon="send"
            isLoading={isBusy}
            disabled={isDisabled}
            className={styles.send}
          >
            Send
          </Button>
        </div>
      </div>
      {validationMessage && (
        <p id={messageId} className={styles.validationMessage} role="alert">
          {validationMessage}
        </p>
      )}
    </form>
  );
}
