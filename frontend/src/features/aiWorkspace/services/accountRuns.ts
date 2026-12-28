import type { AppError } from "../../../errors";
import { asString, isObject } from "../../../utils/guards";

/**
 * Runs that act with a person's own account (an integration they connected): what the backend
 * refuses to anyone else, and what to tell the starter when their account stops a run.
 */

/** The backend's problem code for a step only the run's starter may take. */
const STARTER_ONLY_CODE = "run.starter_only";

export function isStarterOnlyRefusal(error: AppError): boolean {
  return (
    error.code === "FORBIDDEN" &&
    isObject(error.cause) &&
    asString(error.cause.problemCode) === STARTER_ONLY_CODE
  );
}

const CONNECT_ADVICE =
  "It uses your own account, and you haven't connected a usable one to its integration. Connect your account on the Integrations screen, then run the workflow again.";

const ACCOUNT_FAILURES: Readonly<Record<string, string>> = {
  "tool.denied.credential_unavailable": CONNECT_ADVICE,
  "mcp.authorization_required": CONNECT_ADVICE,
  "mcp.auth_failed":
    "The integration's server refused the credential. If it uses your own account, connect it again on the Integrations screen, then run the workflow again.",
};

/** What a person can do about a run that stopped over an account; "" for any other failure. */
export function describeAccountFailure(failureCode: string): string {
  return ACCOUNT_FAILURES[failureCode] ?? "";
}
