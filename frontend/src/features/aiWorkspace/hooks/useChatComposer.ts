import { useEffect, useRef, useState, type ChangeEvent, type KeyboardEvent } from "react";
import {
  createAttachment,
  revokeAttachmentPreviews,
  validateAttachmentFiles,
} from "../attachmentRules";
import { toAppError } from "../../../errors";
import type { ChatAttachment, SubmitPayload } from "../types";

export const MAX_MESSAGE_LENGTH = 2000;
export const EMPTY_MESSAGE_ERROR = "Enter a message or attach a file before sending.";
/** The workflow runs on an instruction; documents alone do not tell it what to do with them. */
export const INSTRUCTION_REQUIRED_ERROR = "Describe what the workflow should do with your files.";

/**
 * Draft text, attachments and submit behaviour for the chat box: Enter sends, Shift + Enter
 * adds a new line, a message that cannot be sent is refused with a reason, and nothing is sent
 * while a request is busy. `getSubmitBlocker` reports what, besides an empty draft, stops a send.
 * When `onSubmit` returns a promise, the draft stays until it resolves, and a rejection is shown
 * as the reason the message was not sent (used for replies the backend must accept).
 * `isTextRequired` is false for a reply to an agent: documents alone are a valid answer.
 */
export function useChatComposer(
  onSubmit: (payload: SubmitPayload) => void | Promise<void>,
  isBusy: boolean,
  getSubmitBlocker: (attachmentCount: number) => string | null,
  isTextRequired = true,
) {
  const [draft, setDraft] = useState("");
  const [attachments, setAttachments] = useState<ChatAttachment[]>([]);
  const [validationMessage, setValidationMessage] = useState<string | null>(null);
  const [isSending, setIsSending] = useState(false);
  const textAreaRef = useRef<HTMLTextAreaElement>(null);

  // Unsent attachments own object URLs; release them if the composer goes away.
  const unsentAttachmentsRef = useRef<ChatAttachment[]>([]);
  useEffect(() => {
    unsentAttachmentsRef.current = attachments;
  }, [attachments]);
  useEffect(() => {
    return () => revokeAttachmentPreviews(unsentAttachmentsRef.current);
  }, []);

  function clearSent() {
    setDraft("");
    setAttachments([]);
    setValidationMessage(null);
  }

  function submit() {
    if (isBusy || isSending) return;
    const text = draft.trim();
    if (!text && attachments.length === 0) {
      setValidationMessage(EMPTY_MESSAGE_ERROR);
      return;
    }
    const blocker = getSubmitBlocker(attachments.length);
    if (blocker) {
      setValidationMessage(blocker);
      return;
    }
    if (!text && isTextRequired) {
      setValidationMessage(INSTRUCTION_REQUIRED_ERROR);
      return;
    }
    // Sent attachments hand their object URLs to the conversation, so they are not revoked here.
    const pendingSend = onSubmit({ text, attachments });
    if (!pendingSend) {
      clearSent();
      return;
    }
    setIsSending(true);
    pendingSend
      .then(clearSent)
      .catch((thrownError: unknown) => setValidationMessage(toAppError(thrownError).message))
      .finally(() => setIsSending(false));
  }

  function handleChange(event: ChangeEvent<HTMLTextAreaElement>) {
    setDraft(event.target.value);
    setValidationMessage(null);
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    const isPlainEnter = event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing;
    if (!isPlainEnter) return;
    event.preventDefault();
    submit();
  }

  function addFiles(files: readonly File[]) {
    const { accepted, errors } = validateAttachmentFiles(files, attachments.length);
    if (accepted.length > 0) {
      setAttachments((current) => [...current, ...accepted.map(createAttachment)]);
    }
    setValidationMessage(errors.length > 0 ? errors.join(" ") : null);
  }

  function removeAttachment(attachmentId: string) {
    const removedAttachment = attachments.find((attachment) => attachment.id === attachmentId);
    if (removedAttachment) revokeAttachmentPreviews([removedAttachment]);
    setAttachments((current) => current.filter((attachment) => attachment.id !== attachmentId));
  }

  return {
    draft,
    attachments,
    validationMessage,
    isSending,
    textAreaRef,
    submit,
    addFiles,
    removeAttachment,
    handleChange,
    handleKeyDown,
  };
}
