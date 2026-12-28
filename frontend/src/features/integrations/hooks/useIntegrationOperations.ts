import { useState } from "react";
import { useAppDispatch } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { describeFailure, describeSync } from "../integrationLabels";
import {
  changeToolActivation,
  checkIntegration,
  syncIntegration,
} from "../store/integrationsSlice";
import type { ConnectionTestResult, Integration } from "../types";
import { useRejectionToast } from "./useRejectionToast";

export function describeTest(result: ConnectionTestResult): string {
  if (!result.ok) return `Connection failed. ${describeFailure(result.errorCode)}`;
  const refused = result.rejectedCount > 0 ? `, ${result.rejectedCount} refused` : "";
  return `Connected. The server lists ${result.toolCount} usable tool(s)${refused}.`;
}

/** Test, synchronise and (de)activate: one at a time, each reported when it ends. */
export function useIntegrationOperations(integration: Integration) {
  const dispatch = useAppDispatch();
  const showRejection = useRejectionToast();
  const [runningOperation, setRunningOperation] = useState("");

  async function run(operation: string, work: () => Promise<void>) {
    setRunningOperation(operation);
    try {
      await work();
    } catch (rejection) {
      showRejection(rejection);
    } finally {
      setRunningOperation("");
    }
  }

  return {
    runningOperation,
    test: () =>
      void run("test", async () => {
        const { result } = await dispatch(checkIntegration(integration.id)).unwrap();
        dispatch(toastShown(describeTest(result), result.ok ? "success" : "error"));
      }),
    synchronise: () =>
      void run("sync", async () => {
        const { result } = await dispatch(syncIntegration(integration.id)).unwrap();
        dispatch(toastShown(describeSync(result), "success"));
      }),
    setActive: (catalogToolId: string, isActive: boolean) =>
      void run(catalogToolId, async () => {
        await dispatch(
          changeToolActivation({ integrationId: integration.id, catalogToolId, isActive }),
        ).unwrap();
      }),
  };
}
