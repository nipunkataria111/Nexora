import { Badge } from "../../../components/Badge";
import { EMPTY_VALUE } from "../../../utils/formatters";
import { HEALTH_DISPLAY, PROJECT_STATUS_DISPLAY } from "../projectLabels";
import type { ProjectHealth, ProjectStatus } from "../types";

/** "—" when unknown: the backend's status is write-only (see projectConfigurationApi.ts). */
export function ProjectStatusBadge({ status }: { status: ProjectStatus | null }) {
  if (!status) return <span aria-label="Status unknown">{EMPTY_VALUE}</span>;
  const statusDisplay = PROJECT_STATUS_DISPLAY[status];
  return <Badge tone={statusDisplay.tone}>{statusDisplay.label}</Badge>;
}

/** "—" until the backend reports project health. */
export function ProjectHealthBadge({ health }: { health: ProjectHealth | null }) {
  if (!health) return <span>{EMPTY_VALUE}</span>;
  const healthDisplay = HEALTH_DISPLAY[health];
  return <Badge tone={healthDisplay.tone}>{healthDisplay.label}</Badge>;
}
