import { AppError, toAppError } from "../errors";
import { asString, isObject } from "../utils/guards";
import { apiRequest } from "./apiClient";

/**
 * The RAG API key, issued by the backend to signed-in users (`GET /auth/rag-api-key`) so the
 * browser can upload documents to RAG directly. Fetched on first use and kept in memory only:
 * never in storage, logs or error messages. Cleared when the session ends.
 */
export const RAG_API_KEY_UNAVAILABLE_MESSAGE =
  "Document processing isn't available right now. Try again later.";

/** The response body isn't documented: a JSON string, or an object holding the key. */
const KEY_FIELD_NAMES = ["apiKey", "key", "ragApiKey", "value"] as const;

export function readRagApiKey(payload: unknown): string {
  if (typeof payload === "string") return payload.trim();
  if (!isObject(payload)) return "";
  for (const fieldName of KEY_FIELD_NAMES) {
    const fieldValue = asString(payload[fieldName]).trim();
    if (fieldValue) return fieldValue;
  }
  return "";
}

let ragApiKeyRequest: Promise<string> | null = null;

async function fetchRagApiKey(): Promise<string> {
  let payload: unknown;
  try {
    payload = await apiRequest("/auth/rag-api-key");
  } catch (thrownError) {
    const appError = toAppError(thrownError);
    // A signed-out session keeps its own message; anything else is about this feature.
    if (appError.code === "UNAUTHORIZED") throw appError;
    throw new AppError(appError.code, RAG_API_KEY_UNAVAILABLE_MESSAGE, thrownError);
  }
  const ragApiKey = readRagApiKey(payload);
  if (!ragApiKey) throw new AppError("UNKNOWN_ERROR", RAG_API_KEY_UNAVAILABLE_MESSAGE);
  return ragApiKey;
}

/** The key, fetched once and shared by concurrent callers. A failure isn't remembered. */
export function getRagApiKey(): Promise<string> {
  if (!ragApiKeyRequest) {
    const request = fetchRagApiKey();
    ragApiKeyRequest = request;
    request.catch(() => {
      if (ragApiKeyRequest === request) ragApiKeyRequest = null;
    });
  }
  return ragApiKeyRequest;
}

/** Forgets the key: on sign-out, when RAG rejects it, and between tests. */
export function clearRagApiKey(): void {
  ragApiKeyRequest = null;
}
