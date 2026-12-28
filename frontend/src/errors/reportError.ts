import type { AppError } from "./AppError";

/**
 * The only place errors leave the app for logging/monitoring.
 * Never pass tokens, passwords, raw request/response bodies or full PII in `context`.
 */
export function reportError(error: AppError, context?: Record<string, unknown>): void {
  if (import.meta.env.DEV) {
    console.error(`[${error.code}] ${error.message}`, context ?? {});
  }
  // Production monitoring (e.g. Sentry) is wired in here once the service is chosen.
}
