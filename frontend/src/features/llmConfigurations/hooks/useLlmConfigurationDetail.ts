import { useCallback, useEffect } from "react";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import {
  loadLlmConfigurationDetail,
  selectLlmConfigurationDetail,
  selectLlmConfigurationDetailError,
  selectLlmConfigurationDetailStatus,
} from "../store/llmConfigurationsSlice";

/** Loads (once) and returns a configuration's full detail with explicit loading/error state. */
export function useLlmConfigurationDetail(configurationId: string) {
  const dispatch = useAppDispatch();
  const detail = useAppSelector((state) => selectLlmConfigurationDetail(state, configurationId));
  const status = useAppSelector((state) =>
    selectLlmConfigurationDetailStatus(state, configurationId),
  );
  const error = useAppSelector((state) =>
    selectLlmConfigurationDetailError(state, configurationId),
  );

  const reload = useCallback(() => {
    void dispatch(loadLlmConfigurationDetail(configurationId));
  }, [configurationId, dispatch]);

  useEffect(() => {
    if (status === "idle") reload();
  }, [reload, status]);

  return { detail, isLoading: status === "loading" || status === "idle", error, reload };
}
