import { AppError } from "../../../errors";
import { asArray, asNumber, asString, isObject } from "../../../utils/guards";
import { createRagClient, readErrorReason } from "../../aiWorkspace/documents/ragClient";
import { readRagApiBaseUrl } from "../../tools";
import { DOCUMENT_SERVICE_UNAVAILABLE_MESSAGE, UNNAMED_DOCUMENT_LABEL } from "../documentsLabels";
import type { DocumentVersion, ProjectDocument } from "../types";

/**
 * The RAG API's document endpoints, scoped to one project (`project_id` makes RAG check that the
 * document belongs to it):
 * - `GET {rag}/v1/documents?project_id=&cursor=&limit=` → `DocumentList` (`items[]`, `next_cursor`)
 * - `DELETE {rag}/v1/documents/{document_id}?project_id=` → 204
 * Both go through the RAG client, which adds the key.
 */

/** RAG's largest page (`limit` maximum). */
export const DOCUMENT_PAGE_SIZE = 100;
/** A safety stop: past this many pages the list is cut short instead of paging forever. */
export const MAX_DOCUMENT_PAGES = 50;

export const DOCUMENT_DELETED_ELSEWHERE_MESSAGE = "This document no longer exists.";
const LIST_FAILED_MESSAGE = "The documents couldn't be loaded.";
const DELETE_FAILED_MESSAGE = "The document couldn't be deleted.";

export function normalizeDocumentVersion(payload: unknown): DocumentVersion | null {
  if (!isObject(payload)) return null;
  const versionNo = asNumber(payload.version_no, -1);
  if (versionNo < 0) return null;
  return {
    versionNo,
    status: asString(payload.status),
    contentSha256: asString(payload.content_sha256),
    createdAt: asString(payload.created_at),
    ingestedAt: asString(payload.ingested_at) || null,
  };
}

/** A deleted or id-less record is dropped (null): it is not a document the person can act on. */
export function normalizeDocument(payload: unknown): ProjectDocument | null {
  if (!isObject(payload)) return null;
  const id = asString(payload.document_id);
  if (!id || asString(payload.deleted_at)) return null;
  const versions = asArray(payload.versions)
    .map(normalizeDocumentVersion)
    .filter((version): version is DocumentVersion => version !== null)
    .sort((first, second) => second.versionNo - first.versionNo);
  const currentVersionNo =
    typeof payload.current_version_no === "number" ? payload.current_version_no : null;
  const currentVersion =
    versions.find((version) => version.versionNo === currentVersionNo) ?? versions[0] ?? null;
  const sourceKey = asString(payload.source_key);
  return {
    id,
    name: asString(payload.display_name) || sourceKey || UNNAMED_DOCUMENT_LABEL,
    sourceKey,
    createdAt: asString(payload.created_at),
    currentVersionNo: currentVersion?.versionNo ?? null,
    status: currentVersion?.status ?? "",
    versions,
  };
}

interface DocumentPage {
  documents: ProjectDocument[];
  nextCursor: string | null;
}

export function normalizeDocumentPage(payload: unknown): DocumentPage {
  const record = isObject(payload) ? payload : {};
  return {
    documents: asArray(record.items)
      .map(normalizeDocument)
      .filter((document): document is ProjectDocument => document !== null),
    nextCursor: asString(record.next_cursor) || null,
  };
}

function describeFailure(fallbackMessage: string) {
  return (status: number, payload: unknown): AppError => {
    const details = { status };
    if (status === 404) {
      return new AppError("NOT_FOUND", DOCUMENT_DELETED_ELSEWHERE_MESSAGE, details);
    }
    const reason = readErrorReason(payload);
    const message = reason ? `${fallbackMessage} (${reason})` : fallbackMessage;
    return new AppError(status >= 500 ? "SERVER_ERROR" : "UNKNOWN_ERROR", message, details);
  };
}

function requireRagClient(ragApiBaseUrl: string) {
  if (!ragApiBaseUrl) throw new AppError("UNKNOWN_ERROR", DOCUMENT_SERVICE_UNAVAILABLE_MESSAGE);
  return createRagClient({ ragApiBaseUrl });
}

/** Every document of the project, newest first as RAG returns them, following the cursor. */
export async function fetchProjectDocuments(
  projectId: string,
  signal: AbortSignal,
  ragApiBaseUrl = readRagApiBaseUrl(),
): Promise<ProjectDocument[]> {
  const ragRequest = requireRagClient(ragApiBaseUrl);
  const documents: ProjectDocument[] = [];
  let cursor: string | null = null;
  for (let pageCount = 0; pageCount < MAX_DOCUMENT_PAGES; pageCount += 1) {
    const query = new URLSearchParams({ project_id: projectId, limit: String(DOCUMENT_PAGE_SIZE) });
    if (cursor) query.set("cursor", cursor);
    const payload = await ragRequest(
      `/v1/documents?${query.toString()}`,
      {},
      describeFailure(LIST_FAILED_MESSAGE),
      signal,
    );
    const page = normalizeDocumentPage(payload);
    documents.push(...page.documents);
    cursor = page.nextCursor;
    if (!cursor) break;
  }
  return documents;
}

export async function deleteProjectDocument(
  projectId: string,
  documentId: string,
  ragApiBaseUrl = readRagApiBaseUrl(),
): Promise<void> {
  const ragRequest = requireRagClient(ragApiBaseUrl);
  const query = new URLSearchParams({ project_id: projectId });
  await ragRequest(
    `/v1/documents/${encodeURIComponent(documentId)}?${query.toString()}`,
    { method: "DELETE" },
    describeFailure(DELETE_FAILED_MESSAGE),
    new AbortController().signal,
  );
}
