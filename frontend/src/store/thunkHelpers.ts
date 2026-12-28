import { reportError, serializeAppError, toAppError, type SerializedAppError } from "../errors";
import type { RecentDetails, RecentDetailScope } from "./recentDetails";
import type { RootState } from "./store";

export type RequestStatus = "idle" | "loading" | "succeeded" | "failed";

export interface ThunkExtra {
  recentDetails: RecentDetails;
}

export interface ThunkConfig {
  rejectValue: SerializedAppError;
  extra: ThunkExtra;
}

/**
 * `condition` for a detail load: skips the request when the store already holds the record and
 * the server returned it in the last 30 s (it was just loaded, created or saved).
 */
export function unlessRecentlyReceived(
  scope: RecentDetailScope,
  selectDetail: (state: RootState, id: string) => unknown,
) {
  return (id: string, { getState, extra }: { getState: () => unknown; extra: ThunkExtra }) =>
    !(selectDetail(getState() as RootState, id) && extra.recentDetails.isRecent(scope, id));
}

/** Classifies, reports (except user-correctable validation/auth) and serializes a thunk failure. */
export function toRejectedValue(thrownError: unknown, action: string): SerializedAppError {
  const appError = toAppError(thrownError);
  const isExpected = ["VALIDATION_ERROR", "UNAUTHORIZED", "NO_PROJECT"].includes(appError.code);
  if (!isExpected) {
    reportError(appError, { action });
  }
  return serializeAppError(appError);
}
