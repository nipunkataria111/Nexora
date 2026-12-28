import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import {
  loadLlmConfigurations,
  selectLlmConfigurationListError,
  selectLlmConfigurationListStatus,
  selectLlmConfigurationSummaries,
} from "../store/llmConfigurationsSlice";

const VIEW_SEARCH_PARAM = "view";

type FormDialogState =
  { mode: "closed" } | { mode: "create" } | { mode: "edit"; configurationId: string };

/** Owns list loading plus which overlay is open. The viewed configuration lives in the URL so it is shareable. */
export function useLlmConfigurationsPage() {
  const dispatch = useAppDispatch();
  const [searchParams, setSearchParams] = useSearchParams();
  const summaries = useAppSelector(selectLlmConfigurationSummaries);
  const listStatus = useAppSelector(selectLlmConfigurationListStatus);
  const listError = useAppSelector(selectLlmConfigurationListError);
  const [formDialog, setFormDialog] = useState<FormDialogState>({ mode: "closed" });
  const [pendingDeleteId, setPendingDeleteId] = useState<string | null>(null);

  const reloadList = useCallback(() => {
    void dispatch(loadLlmConfigurations());
  }, [dispatch]);

  useEffect(() => {
    reloadList();
  }, [reloadList]);

  const viewedConfigurationId = searchParams.get(VIEW_SEARCH_PARAM);

  const openView = useCallback(
    (configurationId: string) => {
      setSearchParams((currentParams) => {
        currentParams.set(VIEW_SEARCH_PARAM, configurationId);
        return currentParams;
      });
    },
    [setSearchParams],
  );

  const closeView = useCallback(() => {
    setSearchParams((currentParams) => {
      currentParams.delete(VIEW_SEARCH_PARAM);
      return currentParams;
    });
  }, [setSearchParams]);

  return {
    summaries,
    isListLoading: listStatus === "loading" || listStatus === "idle",
    listErrorMessage: listError?.message ?? null,
    reloadList,
    viewedConfigurationId,
    openView,
    closeView,
    formDialog,
    openCreate: () => setFormDialog({ mode: "create" }),
    openEdit: (configurationId: string) => setFormDialog({ mode: "edit", configurationId }),
    closeForm: () => setFormDialog({ mode: "closed" }),
    pendingDeleteId,
    requestDelete: (configurationId: string) => setPendingDeleteId(configurationId),
    cancelDelete: () => setPendingDeleteId(null),
  };
}
