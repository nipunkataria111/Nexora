import { apiRequest } from "../../../api/apiClient";
import { AppError } from "../../../errors";
import { asArray, asString, isObject } from "../../../utils/guards";
import type {
  KnowledgeDocument,
  KnowledgeDocumentType,
  KnowledgePage,
  KnowledgeQuery,
} from "../types";

/**
 * Knowledge documents are approved copies of a completed run's final output.
 * - `POST /knowledge/approve` { projectId, workflowRunId, title? } → 201 (saved) or 200 (already saved);
 *   409 `knowledge.duplicate_title` when another document of the project has the title
 * - `GET /knowledge/title-check?projectId&title` → { available, suggestion }
 * - `GET /knowledge?projectId&workflowId&q&limit&cursor` → { items, page: { nextCursor } }
 * - `GET /knowledge/{id}` → the document with its complete `content`
 * - `GET /knowledge/workflow-runs/{runId}` → { items } (the documents saved from that run)
 * - `PATCH /knowledge/{id}` { title } → the renamed document; 409 `knowledge.duplicate_title`
 * - `DELETE /knowledge/{id}` → 204
 * The browser never sends the content: the backend reads it from the run.
 */
export const KNOWLEDGE_PAGE_SIZE = 20;

const DOCUMENT_TYPES: readonly string[] = ["markdown", "text", "json"];

function invalid(): AppError {
  return new AppError("UNKNOWN_ERROR", "Received an invalid knowledge document from the server.");
}

export function normalizeKnowledgeDocument(payload: unknown): KnowledgeDocument {
  if (!isObject(payload)) throw invalid();
  const id = asString(payload.id);
  const workflowRunId = asString(payload.workflowRunId);
  if (!id || !workflowRunId) throw invalid();
  const type = asString(payload.documentType);
  return {
    id,
    projectId: asString(payload.projectId),
    projectName: asString(payload.projectName),
    workflowId: asString(payload.workflowId),
    workflowName: asString(payload.workflowName),
    workflowRunId,
    title: asString(payload.title) || "Untitled document",
    preview: asString(payload.preview),
    content: typeof payload.content === "string" ? payload.content : null,
    documentType: (DOCUMENT_TYPES.includes(type) ? type : "markdown") as KnowledgeDocumentType,
    approvedAt: asString(payload.approvedAt),
  };
}

export function normalizeKnowledgePage(payload: unknown): KnowledgePage {
  if (!isObject(payload)) throw invalid();
  const page = isObject(payload.page) ? payload.page : {};
  return {
    documents: asArray(payload.items).map(normalizeKnowledgeDocument),
    nextCursor: asString(page.nextCursor) || null,
  };
}

export async function fetchKnowledgeDocuments(
  query: KnowledgeQuery,
  signal?: AbortSignal,
): Promise<KnowledgePage> {
  const params = new URLSearchParams({ limit: String(query.limit ?? KNOWLEDGE_PAGE_SIZE) });
  params.set("projectId", query.projectId);
  if (query.workflowId) params.set("workflowId", query.workflowId);
  if (query.search?.trim()) params.set("q", query.search.trim());
  if (query.cursor) params.set("cursor", query.cursor);
  return normalizeKnowledgePage(await apiRequest(`/knowledge?${params.toString()}`, { signal }));
}

export async function fetchKnowledgeDocument(
  documentId: string,
  signal?: AbortSignal,
): Promise<KnowledgeDocument> {
  return normalizeKnowledgeDocument(
    await apiRequest(`/knowledge/${encodeURIComponent(documentId)}`, { signal }),
  );
}

export interface KnowledgeTitleCheck {
  /** No other document of the project has the title that was asked about. */
  available: boolean;
  /** The next free default name: `untitled-1`, `untitled-2`, … */
  suggestion: string;
}

/** Asked of the backend, which sees every document of the project, not only those this person can open. */
export async function checkKnowledgeTitle(
  projectId: string,
  title: string,
  signal?: AbortSignal,
): Promise<KnowledgeTitleCheck> {
  const params = new URLSearchParams({ projectId, title });
  const payload = await apiRequest(`/knowledge/title-check?${params.toString()}`, { signal });
  if (!isObject(payload) || !asString(payload.suggestion)) throw invalid();
  return { available: payload.available !== false, suggestion: asString(payload.suggestion) };
}

/** The save was refused because another document of the project has the title. */
export function isDuplicateTitleError(error: unknown): boolean {
  return (
    error instanceof AppError &&
    isObject(error.cause) &&
    error.cause.problemCode === "knowledge.duplicate_title"
  );
}

/** The document saved from a run, or null when it has not been saved (e.g. after a refresh, to show the right button). */
export async function fetchRunKnowledgeDocument(
  workflowRunId: string,
  signal?: AbortSignal,
): Promise<KnowledgeDocument | null> {
  const payload = await apiRequest(
    `/knowledge/workflow-runs/${encodeURIComponent(workflowRunId)}`,
    {
      signal,
    },
  );
  const first = isObject(payload) ? asArray(payload.items)[0] : undefined;
  return first === undefined ? null : normalizeKnowledgeDocument(first);
}

/** Approves a run's final document. Safe to repeat: the backend returns the document it already saved. Never retried automatically. */
export async function approveKnowledgeDocument(
  projectId: string,
  workflowRunId: string,
  title?: string,
  signal?: AbortSignal,
): Promise<KnowledgeDocument> {
  return normalizeKnowledgeDocument(
    await apiRequest("/knowledge/approve", {
      method: "POST",
      // Without a title the backend takes one from the document.
      body: { projectId, workflowRunId, title },
      signal,
    }),
  );
}

/** Gives a document another title. Refused (`isDuplicateTitleError`) when another one has it. */
export async function renameKnowledgeDocument(
  documentId: string,
  title: string,
  signal?: AbortSignal,
): Promise<KnowledgeDocument> {
  return normalizeKnowledgeDocument(
    await apiRequest(`/knowledge/${encodeURIComponent(documentId)}`, {
      method: "PATCH",
      body: { title },
      signal,
    }),
  );
}

export async function deleteKnowledgeDocument(
  documentId: string,
  signal?: AbortSignal,
): Promise<void> {
  await apiRequest(`/knowledge/${encodeURIComponent(documentId)}`, { method: "DELETE", signal });
}
