import { ROUTE_PATHS } from "../../router/routePaths";
import type { WorkflowDetailTabId } from "./hooks/useWorkflowDetail";

export function buildWorkflowDetailPath(workflowId: string, tabId?: WorkflowDetailTabId): string {
  const detailPath = `${ROUTE_PATHS.workflows}/${encodeURIComponent(workflowId)}`;
  return tabId && tabId !== "builder" ? `${detailPath}?tab=${tabId}` : detailPath;
}
