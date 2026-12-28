import { Badge } from "../../../components/Badge";
import { EMPTY_VALUE } from "../../../utils/formatters";
import { SKILL_STATUS_DISPLAY } from "../skillLabels";
import type { SkillStatus } from "../types";

/** "—" while the backend has no skill status. */
export function SkillStatusBadge({ status }: { status: SkillStatus | null }) {
  if (!status) return <span aria-label="Status unknown">{EMPTY_VALUE}</span>;
  const statusDisplay = SKILL_STATUS_DISPLAY[status];
  return <Badge tone={statusDisplay.tone}>{statusDisplay.label}</Badge>;
}
