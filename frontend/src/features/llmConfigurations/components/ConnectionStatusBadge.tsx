import { Badge } from "../../../components/Badge";
import { EMPTY_VALUE } from "../../../utils/formatters";
import { CONNECTION_STATUS_DISPLAY } from "../llmConfigurationLabels";
import type { LlmConnectionStatus } from "../types";

/** "—" until a connection test runs: the backend doesn't store connection health. */
export function ConnectionStatusBadge({ status }: { status: LlmConnectionStatus | null }) {
  if (!status) return <span aria-label="Not tested">{EMPTY_VALUE}</span>;
  const statusDisplay = CONNECTION_STATUS_DISPLAY[status];
  return <Badge tone={statusDisplay.tone}>{statusDisplay.label}</Badge>;
}
