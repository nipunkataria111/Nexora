import { notifyAccessRefused } from "../authorization/authorizationEvents";
import { AppError, type ErrorCode } from "../errors";
import { abortableSleep } from "../utils/abortableSleep";
import { asString, isObject } from "../utils/guards";
import { apiConfig, buildApiUrl } from "./apiConfig";

type HttpMethod = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

interface RequestOptions {
  method?: HttpMethod;
  body?: unknown;
  signal?: AbortSignal;
  timeoutMs?: number;
  /** Retries apply to idempotent GET requests only. */
  retries?: number;
  /** "blob" returns the body of a successful response as a `Blob` (file downloads). Default "json". */
  responseType?: "json" | "blob";
  /** Extra request headers, e.g. `If-Match` on an update. */
  headers?: Record<string, string>;
  /** Receives the successful response, for headers such as `ETag`. */
  onResponse?: (response: Response) => void;
}

type UnauthorizedHandler = () => void;
type AccessTokenProvider = () => Promise<string | null>;

let unauthorizedHandler: UnauthorizedHandler | null = null;
let accessTokenProvider: AccessTokenProvider | null = null;

/** Registered once at startup so the client can clear the session on 401 without importing the store. */
export function setUnauthorizedHandler(handler: UnauthorizedHandler | null): void {
  unauthorizedHandler = handler;
}

/**
 * Registered at startup in Entra ID mode: every request then carries `Authorization: Bearer`.
 * Without a provider, requests rely on the backend's session cookie instead.
 */
export function setAccessTokenProvider(provider: AccessTokenProvider | null): void {
  accessTokenProvider = provider;
}

const DEFAULT_ERROR_MESSAGES: Record<ErrorCode, string> = {
  NETWORK_ERROR: "We couldn't reach the server. Check your connection and try again.",
  UNAUTHORIZED: "Your session has expired. Please sign in again.",
  FORBIDDEN: "You don't have permission to do that.",
  NOT_FOUND: "We couldn't find what you were looking for.",
  VALIDATION_ERROR: "Some fields need your attention.",
  SERVER_ERROR: "Something went wrong on our side. Please try again.",
  UPSTREAM_REJECTED: "A connected service rejected the request. Check its credentials.",
  NO_PROJECT: "Select a project in the top bar first. If there are none, ask an admin for access.",
  UNKNOWN_ERROR: "Something went wrong. Please try again.",
};

function classifyStatus(status: number): ErrorCode {
  if (status === 401) return "UNAUTHORIZED";
  if (status === 403) return "FORBIDDEN";
  if (status === 404) return "NOT_FOUND";
  // 409 Conflict (e.g. a duplicate name) and 412 (changed by someone else since it was read) are
  // user-correctable, so they're treated as validation errors.
  if (status === 400 || status === 409 || status === 412 || status === 422) {
    return "VALIDATION_ERROR";
  }
  if (status >= 500) return "SERVER_ERROR";
  return "UNKNOWN_ERROR";
}

/** Backend field names (`name`, `$.Name`) as the UI keys them. */
function toFieldKey(backendFieldName: string): string {
  const bareName = backendFieldName.replace(/^\$\./, "");
  return bareName.charAt(0).toLowerCase() + bareName.slice(1);
}

/** The request part a validation `loc` starts with; the field's own name follows it. */
const REQUEST_LOCATIONS = new Set(["body", "query", "path", "header"]);

/** Problem-details `errors`: `[{ loc: ["body", "name"], msg }]`, one entry per problem. */
function readProblemList(problems: unknown[]): Record<string, unknown> {
  const messagesByField: Record<string, unknown> = {};
  problems.filter(isObject).forEach((problem) => {
    const location = (Array.isArray(problem.loc) ? problem.loc : [])
      .map((part) => String(part))
      .filter((part) => !REQUEST_LOCATIONS.has(part));
    const fieldName = location[0];
    if (fieldName) messagesByField[fieldName] ??= asString(problem.msg);
  });
  return messagesByField;
}

/**
 * Field errors from either shape: the backend's problem list (`errors: [{ loc, msg }]`) or a map
 * (`errors: { name: ["…"] }`, `fieldErrors: { name: "…" }`).
 */
function parseFieldErrors(payload: unknown): Record<string, string> | undefined {
  if (!isObject(payload)) return undefined;
  const rawErrors = Array.isArray(payload.errors)
    ? readProblemList(payload.errors)
    : isObject(payload.errors)
      ? payload.errors
      : isObject(payload.fieldErrors)
        ? payload.fieldErrors
        : null;
  if (!rawErrors) return undefined;
  const fieldErrors: Record<string, string> = {};
  Object.entries(rawErrors).forEach(([fieldName, fieldMessages]) => {
    const message = Array.isArray(fieldMessages)
      ? asString(fieldMessages[0])
      : asString(fieldMessages);
    if (message) fieldErrors[toFieldKey(fieldName)] = message;
  });
  return Object.keys(fieldErrors).length > 0 ? fieldErrors : undefined;
}

/**
 * Validation and permission messages are surfaced from the backend (problem-details `detail`
 * or `title`, which are written for users); every other code uses a friendly default so
 * internals never leak into the UI.
 */
function getApiErrorMessage(code: ErrorCode, payload: unknown): string {
  // Some validation refusals are answered with the message alone, as a JSON string.
  if (code === "VALIDATION_ERROR" && typeof payload === "string" && payload.trim()) return payload;
  if (!isObject(payload)) return DEFAULT_ERROR_MESSAGES[code];
  const problemMessage = asString(payload.detail) || asString(payload.title);
  if (code === "VALIDATION_ERROR") {
    const backendMessage = asString(payload.message) || problemMessage;
    if (backendMessage) return backendMessage;
  }
  // Problem-details titles such as "Administrator permission is required." explain the denial.
  if (code === "FORBIDDEN" && problemMessage) return problemMessage;
  return DEFAULT_ERROR_MESSAGES[code];
}

/**
 * Whether a 401 means the user's own sign-in was rejected. The backend marks those with a
 * `WWW-Authenticate: Bearer` challenge and/or an `auth.*` problem code ("auth.required").
 * Any other 401 (e.g. an LLM provider rejecting a stored API key, passed through by the
 * backend) is about a downstream service and must not sign the user out.
 */
function isSessionRejection(response: Response, payload: unknown): boolean {
  if (response.headers.get("WWW-Authenticate")?.toLowerCase().startsWith("bearer")) return true;
  const problemCode = isObject(payload) ? asString(payload.code) : "";
  if (problemCode) return problemCode.startsWith("auth.");
  // A bare 401 (no body) comes from the auth middleware; any explanation means another service.
  return !isObject(payload) || Object.keys(payload).length === 0;
}

function describeUpstreamRejection(payload: unknown): string {
  const record = isObject(payload) ? payload : {};
  const nestedError = isObject(record.error) ? asString(record.error.message) : "";
  const reason =
    asString(record.detail) || asString(record.title) || asString(record.message) || nestedError;
  return reason
    ? `A connected service rejected the request: ${reason}`
    : "A connected service rejected the request. Check its credentials.";
}

/** How often a rate-limited request is sent again, and the longest single wait. */
const RATE_LIMIT_ATTEMPTS = 5;
const MAX_RATE_LIMIT_WAIT_MS = 10_000;

/**
 * `fetch` that waits out the backend's rate limit: a 429 wasn't processed, so any request is safe
 * to send again after the `Retry-After` it names.
 */
async function fetchWithinRateLimit(url: string, init: RequestInit): Promise<Response> {
  for (let attempt = 1; ; attempt += 1) {
    const response = await fetch(url, init);
    if (response.status !== 429 || attempt === RATE_LIMIT_ATTEMPTS) return response;
    const seconds = Number(response.headers.get("Retry-After")) || 1;
    await abortableSleep(
      Math.min(seconds * 1000, MAX_RATE_LIMIT_WAIT_MS),
      init.signal ?? new AbortController().signal,
    );
  }
}

async function readJsonSafely(response: Response): Promise<unknown> {
  const responseText = await response.text();
  if (!responseText) return null;
  try {
    return JSON.parse(responseText) as unknown;
  } catch {
    return null;
  }
}

async function executeRequest(path: string, options: RequestOptions): Promise<unknown> {
  const {
    method = "GET",
    body,
    signal,
    timeoutMs = apiConfig.requestTimeoutMs,
    responseType = "json",
  } = options;
  const timeoutController = new AbortController();
  const timeoutId = setTimeout(() => timeoutController.abort(), timeoutMs + MAX_RATE_LIMIT_WAIT_MS);
  const combinedSignal = signal
    ? AbortSignal.any([signal, timeoutController.signal])
    : timeoutController.signal;

  const accessToken = accessTokenProvider ? await accessTokenProvider() : null;

  let response: Response;
  try {
    response = await fetchWithinRateLimit(buildApiUrl(path), {
      method,
      // Bearer-token requests don't need cookies; cookie sessions do.
      credentials: accessTokenProvider ? "omit" : "include",
      headers: {
        Accept: responseType === "blob" ? "*/*" : "application/json",
        ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
        // FormData sets its own multipart Content-Type (with the boundary).
        ...(body === undefined || body instanceof FormData
          ? {}
          : { "Content-Type": "application/json" }),
        ...options.headers,
      },
      body: body === undefined || body instanceof FormData ? body : JSON.stringify(body),
      signal: combinedSignal,
    });
  } catch (networkError) {
    throw new AppError("NETWORK_ERROR", DEFAULT_ERROR_MESSAGES.NETWORK_ERROR, networkError);
  } finally {
    clearTimeout(timeoutId);
  }

  if (response.ok) options.onResponse?.(response);

  if (response.ok && responseType === "blob") {
    try {
      // Built from the bytes so it's this page's own `Blob` (fetch's can come from another realm,
      // e.g. Node's under jsdom, and then fails `instanceof Blob`).
      const contentType = response.headers.get("Content-Type") ?? "";
      return new Blob([await response.arrayBuffer()], { type: contentType });
    } catch (readError) {
      throw new AppError("NETWORK_ERROR", DEFAULT_ERROR_MESSAGES.NETWORK_ERROR, readError);
    }
  }

  const payload = await readJsonSafely(response);
  if (response.ok) return payload;
  throw toResponseError(response, payload);
}

/** The error a failed response stands for; a 401 for the user's own session also signs them out. */
function toResponseError(response: Response, payload: unknown): AppError {
  if (response.status === 401 && !isSessionRejection(response, payload)) {
    return new AppError("UPSTREAM_REJECTED", describeUpstreamRejection(payload), {
      status: response.status,
      problemCode: isObject(payload) ? asString(payload.code) : "",
    });
  }
  if (response.status === 429) {
    return new AppError("UNKNOWN_ERROR", "Too many requests. Wait a moment, then try again.", {
      status: 429,
    });
  }
  const code = classifyStatus(response.status);
  if (code === "UNAUTHORIZED") unauthorizedHandler?.();
  if (code === "FORBIDDEN") notifyAccessRefused();
  return new AppError(
    code,
    getApiErrorMessage(code, payload),
    // `code` is the backend's machine-readable reason, e.g. "admin.required".
    { status: response.status, problemCode: isObject(payload) ? asString(payload.code) : "" },
    code === "VALIDATION_ERROR" ? parseFieldErrors(payload) : undefined,
  );
}

/**
 * Opens a long-lived GET (e.g. `text/event-stream`) with the same sign-in as every other request
 * and returns its body to read as it arrives. No timeout and no retries: the stream stays open
 * until the server ends it or `signal` aborts, and reconnecting is the caller's decision.
 */
export async function openApiStream(
  path: string,
  { signal, accept = "text/event-stream" }: { signal: AbortSignal; accept?: string },
): Promise<ReadableStream<Uint8Array>> {
  const accessToken = accessTokenProvider ? await accessTokenProvider() : null;
  let response: Response;
  try {
    response = await fetch(buildApiUrl(path), {
      method: "GET",
      credentials: accessTokenProvider ? "omit" : "include",
      cache: "no-store",
      headers: {
        Accept: accept,
        ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
      },
      signal,
    });
  } catch (networkError) {
    throw new AppError("NETWORK_ERROR", DEFAULT_ERROR_MESSAGES.NETWORK_ERROR, networkError);
  }
  if (!response.ok) throw toResponseError(response, await readJsonSafely(response));
  if (!response.body) {
    throw new AppError("NETWORK_ERROR", DEFAULT_ERROR_MESSAGES.NETWORK_ERROR, "Empty stream");
  }
  return response.body;
}

function isRetryable(error: unknown): boolean {
  return (
    error instanceof AppError && (error.code === "NETWORK_ERROR" || error.code === "SERVER_ERROR")
  );
}

async function requestWithRetries(path: string, options: RequestOptions): Promise<unknown> {
  const isIdempotent = (options.method ?? "GET") === "GET";
  const maxAttempts = 1 + (isIdempotent ? (options.retries ?? 1) : 0);

  let lastError: unknown;
  for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
    try {
      return await executeRequest(path, options);
    } catch (requestError) {
      lastError = requestError;
      if (!isRetryable(requestError) || attempt === maxAttempts) break;
    }
  }
  throw lastError;
}

/** GETs in flight, by path: a second identical GET joins the first instead of being sent again. */
const inFlightGets = new Map<string, Promise<unknown>>();

/**
 * Returns the raw, unvalidated payload (a `Blob` for `responseType: "blob"`) — feature API
 * modules must normalize it.
 *
 * Identical GETs made while one is still in flight share its response (e.g. two screens loading
 * the same list, or React StrictMode running a load effect twice in development). Each caller
 * gets its own copy of the payload. A GET with its own abort signal, and a file download, is
 * always sent separately.
 */
export async function apiRequest(path: string, options: RequestOptions = {}): Promise<unknown> {
  const isShareable =
    (options.method ?? "GET") === "GET" &&
    !options.signal &&
    !options.onResponse &&
    options.responseType !== "blob";
  if (!isShareable) return requestWithRetries(path, options);

  const pendingRequest = inFlightGets.get(path);
  if (pendingRequest) return structuredClone(await pendingRequest);

  const request = requestWithRetries(path, options);
  inFlightGets.set(path, request);
  try {
    return await request;
  } finally {
    inFlightGets.delete(path);
  }
}
