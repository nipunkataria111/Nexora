import { useCallback, useState } from "react";
import { useSearchParams } from "react-router";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { useProjectReadyEffect, useProjectScope } from "../../projects";
import {
  loadIntegrationDescriptor,
  loadIntegrations,
  selectIntegrationDescriptor,
  selectIntegrationDescriptorError,
  selectIntegrationListError,
  selectIntegrationListStatus,
  selectIntegrations,
} from "../store/integrationsSlice";

export type IntegrationDialog =
  | { kind: "closed" }
  | { kind: "create" }
  | {
      kind: "edit" | "credential" | "delete" | "disconnect" | "disconnectAccount";
      integrationId: string;
    };

const SELECTED_PARAM = "integration";

export function useIntegrationsPage() {
  const dispatch = useAppDispatch();
  const { projectId, isResolving } = useProjectScope();
  const integrations = useAppSelector(selectIntegrations);
  const listStatus = useAppSelector(selectIntegrationListStatus);
  const listError = useAppSelector(selectIntegrationListError);
  const descriptor = useAppSelector(selectIntegrationDescriptor);
  const descriptorError = useAppSelector(selectIntegrationDescriptorError);
  const [searchParams, setSearchParams] = useSearchParams();
  const [dialog, setDialog] = useState<IntegrationDialog>({ kind: "closed" });

  const load = useCallback(() => {
    void dispatch(loadIntegrations());
    void dispatch(loadIntegrationDescriptor());
  }, [dispatch]);
  useProjectReadyEffect(load);

  const selectedId = searchParams.get(SELECTED_PARAM) ?? "";
  const select = useCallback(
    (integrationId: string) => {
      setSearchParams(integrationId ? { [SELECTED_PARAM]: integrationId } : {}, { replace: true });
    },
    [setSearchParams],
  );

  return {
    projectId,
    integrations,
    isListLoading: isResolving || listStatus === "idle" || listStatus === "loading",
    listErrorMessage: listError?.message ?? descriptorError?.message ?? null,
    reload: load,
    descriptor,
    selected: integrations.find((integration) => integration.id === selectedId) ?? null,
    select,
    dialog,
    openDialog: setDialog,
    closeDialog: useCallback(() => setDialog({ kind: "closed" }), []),
  };
}
