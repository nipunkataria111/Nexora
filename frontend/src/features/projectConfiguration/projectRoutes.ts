import { ROUTE_PATHS } from "../../router/routePaths";

/** Configure page sections in navigation order (Figma 170:5911). */
export const CONFIGURE_SECTIONS = [
  {
    id: "details",
    label: "Details",
    description: "Name and description.",
  },
  {
    id: "domain",
    label: "Domain & PM",
    description: "Business domain and accountable project manager.",
  },
  {
    id: "members",
    label: "Members & functional roles",
    description: "Who works on this project and in which role.",
  },
  {
    id: "phases",
    label: "Phases",
    description: "The project's phases, their order and what each one waits for.",
  },
  {
    id: "workflows",
    label: "Workflow assignment",
    description: "Workflows members can run in this project.",
  },
  {
    id: "agents",
    label: "Agent availability",
    description: "Agents that can be invoked from this project.",
  },
  {
    id: "knowledge",
    label: "Knowledge associations",
    description: "Knowledge items AI agents may use as context.",
  },
  {
    id: "integrations",
    label: "Integration associations",
    description: "External systems connected to this project.",
  },
] as const;

export type ConfigureSectionId = (typeof CONFIGURE_SECTIONS)[number]["id"];

/** Configure sections the backend can save. Agent availability, knowledge and integrations can't be. */
export const EDITABLE_CONFIGURE_SECTIONS: ReadonlySet<ConfigureSectionId> = new Set([
  "details",
  "domain",
  "members",
  "workflows",
]);

/**
 * The sections the Configure page offers. Workflow assignment, Agent availability, Knowledge and
 * Integration associations are not shown there (their components and routes are kept).
 */
const CONFIGURE_PAGE_SECTION_IDS: ReadonlySet<ConfigureSectionId> = new Set([
  "details",
  "domain",
  "members",
  "phases",
]);

export const CONFIGURE_PAGE_SECTIONS = CONFIGURE_SECTIONS.filter((section) =>
  CONFIGURE_PAGE_SECTION_IDS.has(section.id),
);

export function isConfigureSection(candidate: string | null): candidate is ConfigureSectionId {
  return CONFIGURE_SECTIONS.some((section) => section.id === candidate);
}

/** A section the Configure page shows (the others fall back to Details). */
export function isConfigurePageSection(candidate: string | null): candidate is ConfigureSectionId {
  return isConfigureSection(candidate) && CONFIGURE_PAGE_SECTION_IDS.has(candidate);
}

/** The project id when `pathname` is a project's Configure page, else null. */
export function getConfigureProjectId(pathname: string): string | null {
  const match = new RegExp(`^${ROUTE_PATHS.projectConfiguration}/([^/]+)/?$`).exec(pathname);
  if (!match || match[1] === "new") return null;
  return decodeURIComponent(match[1]);
}

/** The section named in a Configure page's query string, or undefined for Details. */
export function readConfigureSection(search: string): ConfigureSectionId | undefined {
  const section = new URLSearchParams(search).get("section");
  return isConfigurePageSection(section) ? section : undefined;
}

/** Router state for the Configure page: opened right after creation, or straight into editing. */
export interface ConfigureLocationState {
  isNewlyCreated?: boolean;
  shouldStartEditing?: boolean;
}

export function buildConfigurePath(projectId: string, sectionId?: ConfigureSectionId): string {
  const configurePath = `${ROUTE_PATHS.projectConfiguration}/${encodeURIComponent(projectId)}`;
  return sectionId && sectionId !== "details"
    ? `${configurePath}?section=${sectionId}`
    : configurePath;
}

/** Lives under Project Configuration so that nav item stays selected while viewing a project. */
export function buildProjectOverviewPath(projectId: string): string {
  return `${ROUTE_PATHS.projectConfiguration}/${encodeURIComponent(projectId)}/overview`;
}

export const ADD_PROJECT_PATH = `${ROUTE_PATHS.projectConfiguration}/new`;
