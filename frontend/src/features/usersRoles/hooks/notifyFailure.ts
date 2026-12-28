import { AppError, serializeAppError, toAppError, type SerializedAppError } from "../../../errors";
import { isObject } from "../../../utils/guards";
import type { AppDispatch } from "../../../store/store";
import { toastShown } from "../../notifications";

function isSerializedError(value: unknown): value is SerializedAppError {
  return isObject(value) && typeof value.code === "string" && typeof value.message === "string";
}

/** A failure from a direct API call (`AppError`) or a thunk's `unwrap()` (already serialized). */
export function toFailure(thrown: unknown): SerializedAppError {
  if (thrown instanceof AppError) return serializeAppError(thrown);
  if (isSerializedError(thrown)) return thrown;
  return serializeAppError(toAppError(thrown));
}

/**
 * Tells the user why an operation failed, using the backend's own explanation for conflicts and
 * permission problems. An expired session is handled by the API client, so it isn't repeated.
 */
export function notifyFailure(dispatch: AppDispatch, thrown: unknown): SerializedAppError {
  const failure = toFailure(thrown);
  if (failure.code !== "UNAUTHORIZED") dispatch(toastShown(failure.message, "error"));
  return failure;
}
