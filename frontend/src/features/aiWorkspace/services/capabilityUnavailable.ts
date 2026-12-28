import { AppError } from "../../../errors";

/**
 * Raised by the adapters for backend features that do not exist yet (see
 * docs/backend-integration-gaps.md). The interface is complete and calls the adapter; the adapter
 * refuses honestly instead of pretending the operation happened.
 */
export class CapabilityUnavailableError extends AppError {
  constructor(public readonly capability: string) {
    super(
      "UNKNOWN_ERROR",
      `${capability} isn't available yet: the platform backend doesn't provide it. Nothing was sent or saved.`,
    );
    this.name = "CapabilityUnavailableError";
  }
}

export function isCapabilityUnavailable(error: unknown): error is CapabilityUnavailableError {
  return error instanceof CapabilityUnavailableError;
}
