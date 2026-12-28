import { lazy } from "react";
import type { RouteObject } from "react-router";
import { ProjectPreviewGuard, RouteGuard, requireAction } from "../authorization";
import { AppShell } from "../layouts/AppShell";
import { findNavigationItem, NAVIGATION_ITEMS } from "../layouts/AppShell/navigation";
import { LandingRedirect } from "./LandingRedirect";
import { ProtectedRoute } from "./ProtectedRoute";
import { ROUTE_PATHS } from "./routePaths";

const AiWorkspacePage = lazy(() => import("../pages/AiWorkspacePage"));
const HistoryPage = lazy(() => import("../pages/HistoryPage"));
const KnowledgePage = lazy(() => import("../pages/KnowledgePage"));
const DocumentsPage = lazy(() => import("../pages/DocumentsPage"));
const LlmConfigurationPage = lazy(() => import("../pages/LlmConfigurationPage"));
const SystemLimitsPage = lazy(() => import("../pages/SystemLimitsPage"));
const AgentsListPage = lazy(() => import("../pages/AgentsPages/AgentsListPage"));
const AgentDetailPage = lazy(() => import("../pages/AgentsPages/AgentDetailPage"));
const AgentEditorPage = lazy(() => import("../pages/AgentsPages/AgentEditorPage"));
const AgentSkillEditorPage = lazy(() => import("../pages/AgentsPages/AgentSkillEditorPage"));
const AgentSkillViewPage = lazy(() => import("../pages/AgentsPages/AgentSkillViewPage"));
const WorkflowsListPage = lazy(() => import("../pages/WorkflowsPages/WorkflowsListPage"));
const ToolsPage = lazy(() => import("../pages/ToolsPage"));
const IntegrationsPage = lazy(() => import("../pages/IntegrationsPage"));
const WorkflowDetailPage = lazy(() => import("../pages/WorkflowsPages/WorkflowDetailPage"));
const ProjectConfigurationListPage = lazy(
  () => import("../pages/ProjectPages/ProjectConfigurationListPage"),
);
const AddProjectPage = lazy(() => import("../pages/ProjectPages/AddProjectPage"));
const ProjectConfigurePage = lazy(() => import("../pages/ProjectPages/ProjectConfigurePage"));
const ProjectOverviewPage = lazy(() => import("../pages/ProjectPages/ProjectOverviewPage"));
const SkillLibraryPage = lazy(() => import("../pages/SkillPages/SkillLibraryPage"));
const SkillDetailPage = lazy(() => import("../pages/SkillPages/SkillDetailPage"));
const SkillEditorPage = lazy(() => import("../pages/SkillPages/SkillEditorPage"));
const UnderDevelopmentPage = lazy(() => import("../pages/UnderDevelopmentPage"));
const SignInPage = lazy(() => import("../pages/SignInPage"));
const UsersAndRolesPage = lazy(() => import("../pages/UsersAndRolesPage"));
const AccessModePage = lazy(() => import("../pages/AccessModePage"));

/** Nav destinations with a built screen. Everything else in the sidebar renders "Under development". */
const BUILT_PAGES: Record<string, RouteObject["element"]> = {
  [ROUTE_PATHS.aiWorkspace]: <AiWorkspacePage />,
  [ROUTE_PATHS.history]: <HistoryPage />,
  [ROUTE_PATHS.knowledge]: <KnowledgePage />,
  [ROUTE_PATHS.documents]: <DocumentsPage />,
  [ROUTE_PATHS.llmConfiguration]: <LlmConfigurationPage />,
  [ROUTE_PATHS.runLimits]: <SystemLimitsPage />,
  [ROUTE_PATHS.agents]: <AgentsListPage />,
  [ROUTE_PATHS.workflows]: <WorkflowsListPage />,
  [ROUTE_PATHS.tools]: <ToolsPage />,
  [ROUTE_PATHS.integrations]: <IntegrationsPage />,
  [ROUTE_PATHS.projectConfiguration]: <ProjectConfigurationListPage />,
  [ROUTE_PATHS.skillLibrary]: <SkillLibraryPage />,
  [ROUTE_PATHS.usersAndRoles]: <UsersAndRolesPage />,
};

/**
 * Every route is wrapped in the access requirement of the navigation item it belongs to, so a
 * direct URL is held to the same rule as the sidebar link. Sub-pages inherit their parent's.
 */
function guarded(
  navigationItemId: string,
  element: RouteObject["element"],
): RouteObject["element"] {
  return (
    <RouteGuard requirement={findNavigationItem(navigationItemId).access}>{element}</RouteGuard>
  );
}

const navigationRoutes: RouteObject[] = NAVIGATION_ITEMS.map((navigationItem) => ({
  path: navigationItem.path,
  element: guarded(
    navigationItem.id,
    BUILT_PAGES[navigationItem.path] ?? (
      <UnderDevelopmentPage navigationItemId={navigationItem.id} />
    ),
  ),
}));

const agentRoutes: RouteObject[] = [
  { path: `${ROUTE_PATHS.agents}/new`, element: guarded("agents", <AgentEditorPage />) },
  { path: `${ROUTE_PATHS.agents}/new/skill`, element: guarded("agents", <AgentSkillEditorPage />) },
  { path: `${ROUTE_PATHS.agents}/:agentId`, element: guarded("agents", <AgentDetailPage />) },
  {
    path: `${ROUTE_PATHS.agents}/:agentId/skills/:skillId`,
    element: guarded("agents", <AgentSkillViewPage />),
  },
  { path: `${ROUTE_PATHS.agents}/:agentId/edit`, element: guarded("agents", <AgentEditorPage />) },
  {
    path: `${ROUTE_PATHS.agents}/:agentId/edit/skill`,
    element: guarded("agents", <AgentSkillEditorPage />),
  },
];

const workflowRoutes: RouteObject[] = [
  {
    path: `${ROUTE_PATHS.workflows}/:workflowId`,
    element: guarded("workflows", <WorkflowDetailPage />),
  },
];

const projectRoutes: RouteObject[] = [
  {
    path: `${ROUTE_PATHS.projectConfiguration}/new`,
    element: (
      <RouteGuard requirement={requireAction("project.create")}>
        <AddProjectPage />
      </RouteGuard>
    ),
  },
  {
    path: `${ROUTE_PATHS.projectConfiguration}/:projectId`,
    element: guarded(
      "project-configuration",
      <ProjectPreviewGuard>
        <ProjectConfigurePage />
      </ProjectPreviewGuard>,
    ),
  },
  {
    path: `${ROUTE_PATHS.projectConfiguration}/:projectId/overview`,
    element: guarded(
      "project-configuration",
      <ProjectPreviewGuard>
        <ProjectOverviewPage />
      </ProjectPreviewGuard>,
    ),
  },
];

const skillRoutes: RouteObject[] = [
  {
    path: `${ROUTE_PATHS.skillLibrary}/:skillId`,
    element: guarded("skill-library", <SkillDetailPage />),
  },
  {
    path: `${ROUTE_PATHS.skillLibrary}/:skillId/edit`,
    element: guarded("skill-library", <SkillEditorPage />),
  },
];

export const routes: RouteObject[] = [
  { path: ROUTE_PATHS.signIn, element: <SignInPage /> },
  {
    path: ROUTE_PATHS.accessMode,
    element: (
      <ProtectedRoute>
        <AccessModePage />
      </ProtectedRoute>
    ),
  },
  {
    element: (
      <ProtectedRoute>
        <AppShell />
      </ProtectedRoute>
    ),
    children: [
      { index: true, element: <LandingRedirect /> },
      ...navigationRoutes,
      ...agentRoutes,
      ...workflowRoutes,
      ...projectRoutes,
      ...skillRoutes,
      { path: "*", element: <LandingRedirect /> },
    ],
  },
];
