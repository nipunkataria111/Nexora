import type { BadgeTone } from "../../components/Badge";
import type { SelectOption } from "../../components/SelectInput";
import type {
  IntegrationStatus,
  KnowledgeStatus,
  ProjectHealth,
  PlanPhase,
  ProjectStatus,
} from "./types";

export const PROJECT_STATUS_DISPLAY: Record<ProjectStatus, { label: string; tone: BadgeTone }> = {
  active: { label: "Active", tone: "success" },
  inactive: { label: "Inactive", tone: "warning" },
  archived: { label: "Archived", tone: "neutral" },
};

export const ALL_FILTER_VALUE = "all";

export const STATUS_FILTER_OPTIONS: readonly SelectOption<string>[] = [
  { value: ALL_FILTER_VALUE, label: "Status: All" },
  { value: "active", label: "Active" },
  { value: "inactive", label: "Inactive" },
  { value: "archived", label: "Archived" },
];

export const INITIAL_STATUS_OPTIONS: readonly SelectOption<"active" | "inactive">[] = [
  { value: "active", label: "Active" },
  { value: "inactive", label: "Inactive" },
];

import { EMPTY_VALUE } from "../../utils/formatters";

export { NOT_AVAILABLE_YET } from "../../utils/formatters";

/** The project's phases, in order, for the Overview. */
export function describePhases(phases: readonly PlanPhase[]): string {
  return phases.length === 0 ? EMPTY_VALUE : phases.map((phase) => phase.name).join(", ");
}

/** Short codes the design uses in the list's role chips ("BA 1"), by role name. */
const ROLE_CODES: Record<string, string> = {
  productowner: "PO",
  businessanalyst: "BA",
  developer: "Dev",
  qaengineer: "QA",
  projectmanager: "PM",
};

/**
 * Role chip code for a backend role name: the design's code when it's a known role, otherwise
 * the initials ("Solution Architect" → "SA") or the first three letters of a single word.
 */
export function functionalRoleCode(roleName: string): string {
  const known = ROLE_CODES[roleName.toLowerCase().replace(/[^a-z]/g, "")];
  if (known) return known;
  const words = roleName
    .trim()
    .split(/[\s_-]+/)
    .filter(Boolean);
  if (words.length > 1) {
    return words
      .map((word) => word.charAt(0).toUpperCase())
      .join("")
      .slice(0, 3);
  }
  const [onlyWord = ""] = words;
  return onlyWord.charAt(0).toUpperCase() + onlyWord.slice(1, 3);
}

export const HEALTH_DISPLAY: Record<ProjectHealth, { label: string; tone: BadgeTone }> = {
  healthy: { label: "Healthy", tone: "success" },
  at_risk: { label: "At risk", tone: "warning" },
  off_track: { label: "Off track", tone: "danger" },
};

export const KNOWLEDGE_STATUS_DISPLAY: Record<KnowledgeStatus, { label: string; tone: BadgeTone }> =
  {
    ready: { label: "Ready", tone: "success" },
    processing: { label: "Processing", tone: "warning" },
    failed: { label: "Failed", tone: "danger" },
  };

export const INTEGRATION_STATUS_DISPLAY: Record<
  IntegrationStatus,
  { label: string; tone: BadgeTone }
> = {
  connected: { label: "Connected", tone: "success" },
  needs_attention: { label: "Needs attention", tone: "warning" },
  disconnected: { label: "Disconnected", tone: "danger" },
};

export const NO_WORKFLOW_VALUE = "";
export const UNASSIGNED_MANAGER_VALUE = "";
