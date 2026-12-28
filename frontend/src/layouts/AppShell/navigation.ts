import {
  ACCESS,
  requireAction,
  requireAnyOf,
  type AccessRequirement,
} from "../../authorization/types";
import type { IconName } from "../../components/Icon";
import { CAN_VIEW_DOCUMENTS } from "../../features/documents/documentsAccess";
import { ROUTE_PATHS } from "../../router/routePaths";

export interface NavigationItem {
  id: string;
  label: string;
  path: string;
  icon: IconName;
  /**
   * Who may open this destination. Required on purpose: a new item can't be added without
   * deciding its access. Hidden from the sidebar and blocked at its URL unless granted.
   */
  access: AccessRequirement;
  /** Kept (route and page still work at its URL) but not listed in the sidebar for now. */
  hiddenFromSidebar?: boolean;
}

export interface NavigationGroup {
  id: string;
  /** Groups without a label render as an unlabeled, divided block (matches the design). */
  label: string | null;
  items: NavigationItem[];
}

export const BREADCRUMB_ROOT_LABEL = "Global Application";

/**
 * Screens open to every approved user: the backend still scopes their data (project membership,
 * `403 project.not_assigned`). A screen the backend guards with `[RequirePermission(code)]`
 * asks for the same code, so it is hidden from, and blocked for, everyone who would only get a
 * `403` from it. Administrators hold every code.
 */
const MEMBERS = ACCESS.authenticated;
/** Platform-level administration (the backend decides who holds it). */
const PLATFORM_ADMINISTRATION = requireAction("platform.administer");
const LLM_CONFIGURATION_ACCESS = requireAction("llm_configuration.manage");
const SKILL_LIBRARY_ACCESS = requireAction("skill.manage");
const AGENTS_ACCESS = requireAnyOf(requireAction("agent.create"), requireAction("agent.update"));
/**
 * The Workflows screens are configuration: they open for people who may change workflows. Someone who only runs them picks them
 * in the AI Workspace. Each action inside is still gated on its own.
 */
const WORKFLOWS_ACCESS = requireAnyOf(
  requireAction("workflow.create"),
  requireAction("workflow.update"),
  requireAction("workflow.delete"),
  requireAction("workflow.publish"),
);
const TOOLS_ACCESS = requireAnyOf(requireAction("tool.create"), requireAction("tool.update"));
/** Managing integrations is configuration: running tools in a workflow does not open it. */
const INTEGRATIONS_ACCESS = requireAnyOf(
  requireAction("tool.create"),
  requireAction("tool.update"),
);
const WORKSPACE_ACCESS = requireAction("run.start");
const HISTORY_ACCESS = requireAnyOf(requireAction("artifact.read"), requireAction("run.start"));
/** Approved documents are read with the project's artifact read action; whoever may start runs may approve their output. */
const KNOWLEDGE_ACCESS = HISTORY_ACCESS;
const PROJECT_CONFIGURATION_ACCESS = requireAnyOf(
  requireAction("project.create"),
  requireAction("project.update"),
  requireAction("project.delete"),
  requireAction("role.assign"),
  requireAction("agent.create"),
  requireAction("agent.update"),
  requireAction("workflow.create"),
  requireAction("workflow.update"),
);
/** The screen has a Users tab (user.read) and Roles and Permissions tabs (role.read / permission.read). */
const USERS_AND_ROLES_ACCESS = requireAnyOf(requireAction("user.read"), requireAction("role.read"));

export const NAVIGATION_GROUPS: readonly NavigationGroup[] = [
  {
    id: "workspace",
    label: "Workspace",
    items: [
      {
        id: "ai-workspace",
        label: "AI Workspace",
        path: ROUTE_PATHS.aiWorkspace,
        icon: "nav-ai-workspace",
        access: WORKSPACE_ACCESS,
      },
      {
        id: "projects",
        label: "Projects",
        path: ROUTE_PATHS.projects,
        icon: "nav-projects",
        access: MEMBERS,
        hiddenFromSidebar: true,
      },
      {
        id: "history",
        label: "History",
        path: ROUTE_PATHS.history,
        icon: "nav-history",
        access: HISTORY_ACCESS,
      },
      {
        id: "knowledge",
        label: "Knowledge",
        path: ROUTE_PATHS.knowledge,
        icon: "nav-knowledge",
        access: KNOWLEDGE_ACCESS,
      },
      {
        id: "documents",
        label: "Documents",
        path: ROUTE_PATHS.documents,
        icon: "file",
        access: CAN_VIEW_DOCUMENTS,
      },
    ],
  },
  {
    id: "configuration",
    label: "Configuration",
    items: [
      {
        id: "project-configuration",
        label: "Project Configuration",
        path: ROUTE_PATHS.projectConfiguration,
        icon: "nav-project-configuration",
        access: PROJECT_CONFIGURATION_ACCESS,
      },
      {
        id: "llm-configuration",
        label: "LLM Configuration",
        path: ROUTE_PATHS.llmConfiguration,
        icon: "nav-llm-configuration",
        access: LLM_CONFIGURATION_ACCESS,
      },
      {
        id: "agents",
        label: "Agents",
        path: ROUTE_PATHS.agents,
        icon: "nav-agents",
        access: AGENTS_ACCESS,
      },
      {
        id: "workflows",
        label: "Workflows",
        path: ROUTE_PATHS.workflows,
        icon: "nav-workflows",
        access: WORKFLOWS_ACCESS,
      },
      {
        id: "tools",
        label: "Tools",
        path: ROUTE_PATHS.tools,
        icon: "node-tool",
        access: TOOLS_ACCESS,
      },
    ],
  },
  {
    id: "standalone",
    label: null,
    items: [
      {
        id: "skill-library",
        label: "Skill Library",
        path: ROUTE_PATHS.skillLibrary,
        icon: "nav-skill-library",
        access: SKILL_LIBRARY_ACCESS,
      },
      {
        id: "integrations",
        label: "Integrations",
        path: ROUTE_PATHS.integrations,
        icon: "nav-integrations",
        access: INTEGRATIONS_ACCESS,
      },
    ],
  },
  {
    id: "administration",
    label: "Administration",
    items: [
      {
        id: "users-and-roles",
        label: "Users & Roles",
        path: ROUTE_PATHS.usersAndRoles,
        icon: "nav-users-roles",
        access: USERS_AND_ROLES_ACCESS,
      },
      {
        id: "run-limits",
        label: "Run Limits",
        path: ROUTE_PATHS.runLimits,
        icon: "sliders",
        access: PLATFORM_ADMINISTRATION,
      },
      {
        id: "general-settings",
        label: "General Settings",
        path: ROUTE_PATHS.generalSettings,
        icon: "nav-general-settings",
        access: PLATFORM_ADMINISTRATION,
      },
      {
        id: "security",
        label: "Security",
        path: ROUTE_PATHS.security,
        icon: "nav-security",
        access: PLATFORM_ADMINISTRATION,
      },
    ],
  },
];

/** The screen a user lands on at "/" when they may open it; otherwise the first one they may. */
export const DEFAULT_LANDING_ITEM_ID = "llm-configuration";

export interface ResolvedNavigationItem extends NavigationItem {
  breadcrumbTrail: string[];
}

/** Every nav destination with its breadcrumb trail, e.g. Global Application › Configuration › Agents. */
export const NAVIGATION_ITEMS: readonly ResolvedNavigationItem[] = NAVIGATION_GROUPS.flatMap(
  (navigationGroup) =>
    navigationGroup.items.map((navigationItem) => ({
      ...navigationItem,
      breadcrumbTrail: [
        BREADCRUMB_ROOT_LABEL,
        ...(navigationGroup.label ? [navigationGroup.label] : []),
        navigationItem.label,
      ],
    })),
);

export function findNavigationItem(itemId: string): ResolvedNavigationItem {
  const navigationItem = NAVIGATION_ITEMS.find((candidate) => candidate.id === itemId);
  if (!navigationItem) throw new Error(`Unknown navigation item: ${itemId}`);
  return navigationItem;
}
