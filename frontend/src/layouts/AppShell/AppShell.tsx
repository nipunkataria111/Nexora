import { Suspense, useState } from "react";
import { Outlet, useLocation, useNavigate } from "react-router";
import { ErrorBoundary } from "../../components/ErrorBoundary";
import { ToastViewport } from "../../features/notifications";
import {
  buildConfigurePath,
  getConfigureProjectId,
  readConfigureSection,
} from "../../features/projectConfiguration/projectRoutes";
import { ProjectSwitcher } from "../../features/projects";
import { ROUTE_PATHS } from "../../router/routePaths";
import { joinClassNames } from "../../utils/joinClassNames";
import styles from "./AppShell.module.scss";
import { GlobalSearch } from "./GlobalSearch/GlobalSearch";
import { DEFAULT_SHELL_LAYOUT, ShellLayoutContext } from "./ShellLayoutContext";
import { Sidebar } from "./Sidebar/Sidebar";
import { TopBarSlotContext } from "./TopBarSlotContext";

// The Project Configuration list and the Skill Library don't work on "the active project", so
// the top bar's project switcher is hidden there. A project's own pages keep it: Overview's
// "Set as active project" shows its result in the switcher.
function isWithoutProjectSwitcher(pathname: string) {
  const path = pathname.length > 1 ? pathname.replace(/\/+$/, "") : pathname;
  return (
    path === ROUTE_PATHS.projectConfiguration ||
    path === ROUTE_PATHS.skillLibrary ||
    path.startsWith(`${ROUTE_PATHS.skillLibrary}/`)
  );
}

export function AppShell() {
  const [isSidebarCollapsed, setIsSidebarCollapsed] = useState(false);
  const [shellLayout, setShellLayout] = useState(DEFAULT_SHELL_LAYOUT);
  // A page puts its own controls here, beside the project switcher (see TopBarPortal).
  const [topBarSlot, setTopBarSlot] = useState<HTMLElement | null>(null);
  const navigate = useNavigate();
  const { pathname, search } = useLocation();
  const hasProjectSwitcher = !isWithoutProjectSwitcher(pathname);
  // A project's Configure page is switched from here, keeping the section; it doesn't change the
  // active project.
  const configureProjectId = getConfigureProjectId(pathname);
  const switcherSelection = configureProjectId
    ? {
        projectId: configureProjectId,
        onSelect: (projectId: string) => {
          if (projectId !== configureProjectId) {
            void navigate(buildConfigurePath(projectId, readConfigureSection(search)));
          }
        },
      }
    : undefined;

  return (
    <ShellLayoutContext.Provider value={setShellLayout}>
      <TopBarSlotContext.Provider value={topBarSlot}>
        <div className={joinClassNames(styles.shell, shellLayout.isFullBleed && styles.fullBleed)}>
          <Sidebar
            isCollapsed={isSidebarCollapsed}
            onToggleCollapsed={() => setIsSidebarCollapsed((wasCollapsed) => !wasCollapsed)}
          />
          <div className={styles.mainColumn}>
            <header className={styles.topBar}>
              {hasProjectSwitcher && <ProjectSwitcher selection={switcherSelection} />}
              <div ref={setTopBarSlot} className={styles.topBarSlot} />
              {shellLayout.hasGlobalSearch && <GlobalSearch />}
            </header>
            <main className={styles.content}>
              <ErrorBoundary fallbackMessage="Something went wrong on this page. Try refreshing.">
                <Suspense fallback={null}>
                  <Outlet />
                </Suspense>
              </ErrorBoundary>
            </main>
          </div>
          <ToastViewport />
        </div>
      </TopBarSlotContext.Provider>
    </ShellLayoutContext.Provider>
  );
}
