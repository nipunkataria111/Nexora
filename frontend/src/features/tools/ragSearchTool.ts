/**
 * The RAG API, where attached documents are uploaded and indexed. Searching them is up to each
 * agent: an agent can do it only when its own configuration maps a RAG search tool (a project
 * tool, managed on the Tools page) and its skill decides to use it. The app never adds that tool
 * to agents and never tells them how to use it.
 */

/**
 * The RAG API's base URL, or "" when not configured (documents can't be attached then). Only an
 * http(s) URL counts: an Azure Pipelines variable missing from the group arrives as the literal
 * text `$(VITE_RAG_API_BASE_URL)`.
 */
export function readRagApiBaseUrl(rawValue = import.meta.env.VITE_RAG_API_BASE_URL): string {
  const baseUrl = (rawValue ?? "").trim().replace(/\/+$/, "");
  return /^https?:\/\//i.test(baseUrl) ? baseUrl : "";
}

/** RAG's limit on `document_ids` per chat request (`CHAT_MAX_DOCUMENT_IDS`). */
export const RAG_MAX_DOCUMENT_IDS = 20;
