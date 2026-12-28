import { clearRagApiKey, getRagApiKey } from "../../../api/ragApiKey";
import { AppError } from "../../../errors";
import { asString, isObject } from "../../../utils/guards";

/**
 * Calls to the RAG API with `Authorization: Bearer <key>`, the key the backend hands to signed-in
 * users (`api/ragApiKey.ts`). The Nexus API client isn't used: it would add the backend's base
 * URL and the user's own token.
 */

export const RAG_UNREACHABLE_MESSAGE =
  "We couldn't reach the document service. Check your connection and try again.";
export const RAG_REFUSED_MESSAGE =
  "Document processing was refused. Ask an admin to check the RAG key.";
export const RAG_BUSY_MESSAGE = "Document processing is busy. Try again shortly.";

/** The reason in RAG's `ErrorEnvelope` (`{ error: { code, message } }`) or a job's `error`. */
export function readErrorReason(record: unknown): string {
  return isObject(record) && isObject(record.error)
    ? asString(record.error.message) || asString(record.error.code)
    : "";
}

/** The failures every RAG call shares; anything else is left to the caller (null). */
function describeCommonFailure(status: number): AppError | null {
  const details = { status };
  if (status === 401 || status === 403) {
    // Not the user's session: RAG refused the key, so this mustn't sign anyone out.
    return new AppError("UPSTREAM_REJECTED", RAG_REFUSED_MESSAGE, details);
  }
  if (status === 429 || status === 503) {
    return new AppError("SERVER_ERROR", RAG_BUSY_MESSAGE, details);
  }
  return null;
}

async function readJsonSafely(response: Response): Promise<unknown> {
  try {
    return (await response.json()) as unknown;
  } catch {
    return null;
  }
}

export interface RagRequest {
  method?: string;
  /** Multipart as is; anything else is sent as JSON. */
  body?: FormData | Record<string, unknown>;
  headers?: Record<string, string>;
}

/** Turns a failed response that isn't a common one into an error the person can act on. */
export type RagFailureDescriber = (status: number, payload: unknown) => AppError;

export interface RagClientOptions {
  /** The RAG API's base URL, without a trailing slash. */
  ragApiBaseUrl: string;
  getApiKey?: () => Promise<string>;
  forgetApiKey?: () => void;
}

export type RagClient = (
  path: string,
  request: RagRequest,
  describeFailure: RagFailureDescriber,
  signal: AbortSignal,
) => Promise<unknown>;

export function createRagClient({
  ragApiBaseUrl,
  getApiKey = getRagApiKey,
  forgetApiKey = clearRagApiKey,
}: RagClientOptions): RagClient {
  /** One RAG call. A refused key is fetched again once, in case it was rotated. */
  return async function ragRequest(path, request, describeFailure, signal) {
    const isJsonBody = request.body !== undefined && !(request.body instanceof FormData);
    for (let attempt = 1; ; attempt += 1) {
      const apiKey = await getApiKey();
      signal.throwIfAborted();
      let response: Response;
      try {
        response = await fetch(`${ragApiBaseUrl}${path}`, {
          method: request.method ?? "GET",
          body: isJsonBody ? JSON.stringify(request.body) : (request.body as FormData | undefined),
          headers: {
            Accept: "application/json",
            ...(isJsonBody ? { "Content-Type": "application/json" } : {}),
            ...request.headers,
            Authorization: `Bearer ${apiKey}`,
          },
          signal,
        });
      } catch (networkError) {
        if (signal.aborted) throw signal.reason;
        throw new AppError("NETWORK_ERROR", RAG_UNREACHABLE_MESSAGE, networkError);
      }
      const payload = await readJsonSafely(response);
      if (response.ok) return payload;
      if ((response.status === 401 || response.status === 403) && attempt === 1) {
        forgetApiKey();
        continue;
      }
      throw describeCommonFailure(response.status) ?? describeFailure(response.status, payload);
    }
  };
}
