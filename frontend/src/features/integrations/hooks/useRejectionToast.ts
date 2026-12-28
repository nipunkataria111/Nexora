import { useCallback } from "react";
import type { SerializedAppError } from "../../../errors";
import { useAppDispatch } from "../../../store/hooks";
import { toastShown } from "../../notifications";

/** Shows why an operation failed; an ended session is handled by the app itself. */
export function useRejectionToast() {
  const dispatch = useAppDispatch();
  return useCallback(
    (rejection: unknown) => {
      const failure = rejection as SerializedAppError;
      if (failure.code !== "UNAUTHORIZED") dispatch(toastShown(failure.message, "error"));
    },
    [dispatch],
  );
}
