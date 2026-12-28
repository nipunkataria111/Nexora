export type ErrorCode =
  | "NETWORK_ERROR"
  | "UNAUTHORIZED"
  | "FORBIDDEN"
  | "NOT_FOUND"
  | "VALIDATION_ERROR"
  | "SERVER_ERROR"
  /** A 401 about a downstream service (e.g. an LLM provider's API key), not the user's session. */
  | "UPSTREAM_REJECTED"
  /** A project-scoped screen opened while no project is selected (or the user has none). */
  | "NO_PROJECT"
  | "UNKNOWN_ERROR";

export class AppError extends Error {
  constructor(
    public readonly code: ErrorCode,
    message: string,
    public readonly cause?: unknown,
    public readonly fieldErrors?: Record<string, string>,
  ) {
    super(message);
    this.name = "AppError";
  }
}

export function isAppError(value: unknown): value is AppError {
  return value instanceof AppError;
}

export function toAppError(error: unknown): AppError {
  if (isAppError(error)) return error;
  return new AppError("UNKNOWN_ERROR", "Something went wrong. Please try again.", error);
}

/** Plain-object form of an AppError, safe to carry through Redux actions. */
export interface SerializedAppError {
  code: ErrorCode;
  message: string;
  fieldErrors?: Record<string, string>;
}

export function serializeAppError(error: AppError): SerializedAppError {
  return { code: error.code, message: error.message, fieldErrors: error.fieldErrors };
}
