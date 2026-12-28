import { nanoid } from "@reduxjs/toolkit";
import { reportError, toAppError } from "../../errors";
import type { ChatAttachment } from "./types";

/**
 * The `File` behind each attachment. Redux state holds only serializable metadata, so the file
 * itself waits here until the attachment is released, which the message's retry may still need.
 */
const attachmentFiles = new Map<string, File>();

/** The file behind an attachment, or null once the attachment has been released. */
export function getAttachmentFile(attachmentId: string): File | null {
  return attachmentFiles.get(attachmentId) ?? null;
}

export const MAX_ATTACHMENTS = 5;
export const MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024;
/** What the RAG ingestion service accepts: every attachment is ingested before the run. */
export const ACCEPTED_FILE_EXTENSIONS = [".pdf", ".docx"] as const;

/** Value for the file input's `accept` attribute. */
export const ACCEPT_ATTRIBUTE = ACCEPTED_FILE_EXTENSIONS.join(",");

const BYTES_PER_KILOBYTE = 1024;
const BYTES_PER_MEGABYTE = BYTES_PER_KILOBYTE * 1024;

function getExtension(fileName: string): string {
  const extensionStart = fileName.lastIndexOf(".");
  return extensionStart === -1 ? "" : fileName.slice(extensionStart).toLowerCase();
}

export function formatFileSize(sizeBytes: number): string {
  if (sizeBytes < BYTES_PER_KILOBYTE) return `${sizeBytes} B`;
  if (sizeBytes < BYTES_PER_MEGABYTE) return `${Math.round(sizeBytes / BYTES_PER_KILOBYTE)} KB`;
  return `${(sizeBytes / BYTES_PER_MEGABYTE).toFixed(1)} MB`;
}

export interface FileValidationResult {
  accepted: File[];
  /** One message per rejected file, plus one when the attachment limit was reached. */
  errors: string[];
}

/** Splits chosen files into those that can be attached and the reasons the others cannot. */
export function validateAttachmentFiles(
  files: readonly File[],
  existingAttachmentCount: number,
): FileValidationResult {
  const accepted: File[] = [];
  const errors: string[] = [];
  let hasReachedLimit = false;

  for (const file of files) {
    if (!(ACCEPTED_FILE_EXTENSIONS as readonly string[]).includes(getExtension(file.name))) {
      errors.push(`${file.name} isn't a supported file type.`);
    } else if (file.size > MAX_ATTACHMENT_BYTES) {
      errors.push(`${file.name} is larger than ${MAX_ATTACHMENT_BYTES / BYTES_PER_MEGABYTE} MB.`);
    } else if (existingAttachmentCount + accepted.length >= MAX_ATTACHMENTS) {
      hasReachedLimit = true;
    } else {
      accepted.push(file);
    }
  }

  if (hasReachedLimit) errors.push(`You can attach up to ${MAX_ATTACHMENTS} files.`);
  return { accepted, errors };
}

function isPreviewable(mimeType: string): boolean {
  return (
    mimeType.startsWith("image/") || mimeType === "application/pdf" || mimeType === "text/plain"
  );
}

/** An object URL for the file, or null when it cannot be previewed (the file still attaches). */
function createPreviewUrl(file: File): string | null {
  if (!isPreviewable(file.type) || typeof URL.createObjectURL !== "function") return null;
  try {
    return URL.createObjectURL(file);
  } catch (thrownError) {
    reportError(toAppError(thrownError), { action: "aiWorkspace/createAttachmentPreview" });
    return null;
  }
}

/**
 * Builds the attachment record; its owner must later release it with `revokeAttachmentPreviews`,
 * which frees both the preview URL, when one was created, and the retained file.
 */
export function createAttachment(file: File): ChatAttachment {
  const id = nanoid();
  attachmentFiles.set(id, file);
  return {
    id,
    name: file.name,
    sizeBytes: file.size,
    mimeType: file.type,
    previewUrl: createPreviewUrl(file),
  };
}

export function isImageAttachment(attachment: ChatAttachment): boolean {
  return attachment.mimeType.startsWith("image/") && attachment.previewUrl !== null;
}

/** Releases what attachments hold: their preview URLs and their retained files. */
export function revokeAttachmentPreviews(attachments: readonly ChatAttachment[]): void {
  for (const attachment of attachments) {
    attachmentFiles.delete(attachment.id);
    if (attachment.previewUrl && typeof URL.revokeObjectURL === "function") {
      URL.revokeObjectURL(attachment.previewUrl);
    }
  }
}
