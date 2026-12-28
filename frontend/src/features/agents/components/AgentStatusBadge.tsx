import { Badge } from "../../../components/Badge";
import { EMPTY_VALUE } from "../../../utils/formatters";
import { AGENT_STATUS_DISPLAY } from "../agentLabels";
import type { AgentStatus } from "../types";

/** "—" while the backend has no agent status. */
export function AgentStatusBadge({ status }: { status: AgentStatus | null }) {
  if (!status) return <span aria-label="Status unknown">{EMPTY_VALUE}</span>;
  const statusDisplay = AGENT_STATUS_DISPLAY[status];
  return <Badge tone={statusDisplay.tone}>{statusDisplay.label}</Badge>;
}
