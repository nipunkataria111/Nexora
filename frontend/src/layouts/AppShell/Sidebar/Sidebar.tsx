import { useCallback, useEffect, useRef, useState } from "react";
import { NavLink, useNavigate } from "react-router";
import { getIdentityProvider } from "../../../auth/identityProvider";
import { sessionCleared } from "../../../auth/authSlice";
import { roleLabelForProject } from "../../../auth/activeProjectRole";
import { useAuth } from "../../../auth/useAuth";
import { selectActiveProjectId } from "../../../features/projects/store/projectsSlice";
import { Icon } from "../../../components/Icon";
import { IconButton } from "../../../components/IconButton";
import { useDismissOnOutsidePointer } from "../../../hooks/useDismissOnOutsidePointer";
import { ROUTE_PATHS } from "../../../router/routePaths";
import { useAppDispatch } from "../../../store/hooks";
import { getInitials } from "../../../utils/formatters";
import { joinClassNames } from "../../../utils/joinClassNames";
import { useVisibleNavigationGroups } from "../useVisibleNavigation";
import styles from "./Sidebar.module.scss";
import { authConfig } from "../../../auth/authConfig";
import { clearAccessTestProfile } from "../../../authorization/accessTestProfile";
import { useAppSelector } from "../../../store/hooks";
import { stopAllWorkflowHubConnections } from "../../../features/aiWorkspace/liveActivity/signalRRunEventSource";

interface SidebarProps {
  isCollapsed: boolean;
  onToggleCollapsed: () => void;
}

export function Sidebar({ isCollapsed, onToggleCollapsed }: SidebarProps) {
  const { user } = useAuth();
  const testProfile = useAppSelector((state) => state.authorization.accessTestProfile);
  const activeProjectId = useAppSelector(selectActiveProjectId);
  const navigationGroups = useVisibleNavigationGroups();
  const roleLabel =
    testProfile?.kind === "administrator"
      ? (user?.roleLabel ?? "")
      : testProfile?.kind === "project-role"
        ? testProfile.roleName
        : user
          ? roleLabelForProject(user, activeProjectId)
          : "";
  const dispatch = useAppDispatch();
  const navigate = useNavigate();
  const accountRef = useRef<HTMLDivElement>(null);
  const [isAccountMenuOpen, setIsAccountMenuOpen] = useState(false);
  const [isSigningOut, setIsSigningOut] = useState(false);
  const closeAccountMenu = useCallback(() => setIsAccountMenuOpen(false), []);

  useDismissOnOutsidePointer(accountRef, isAccountMenuOpen, closeAccountMenu);
  useEffect(() => {
    if (!isAccountMenuOpen) return undefined;
    function closeOnEscape(event: KeyboardEvent) {
      if (event.key === "Escape") closeAccountMenu();
    }
    document.addEventListener("keydown", closeOnEscape);
    return () => document.removeEventListener("keydown", closeOnEscape);
  }, [closeAccountMenu, isAccountMenuOpen]);

  async function signOut() {
    setIsSigningOut(true);
    try {
      await (await getIdentityProvider()).signOut();
    } catch {
      // Complete local sign-out even if the provider cannot clear its account cache.
      try {
        await (await getIdentityProvider()).forgetCredentials();
      } catch {
        // The auth state is still cleared below.
      }
    } finally {
      stopAllWorkflowHubConnections();
      clearAccessTestProfile();
      dispatch(sessionCleared());
      navigate(ROUTE_PATHS.signIn, { replace: true });
      setIsSigningOut(false);
    }
  }

  return (
    <aside className={joinClassNames(styles.sidebar, isCollapsed && styles.collapsed)}>
      <div className={styles.brandRow}>
        <NavLink to={ROUTE_PATHS.root} className={styles.brand} aria-label="NEXORA home">
          <span className={styles.logoMark}>
            <Icon name="logo-mark" size="lg" />
          </span>
          <span className={styles.brandText}>
            <span className={styles.brandName}>NEXORA</span>
            <span className={styles.brandProduct}>AgentOS</span>
          </span>
        </NavLink>
        <IconButton
          icon="sidebar-collapse"
          iconSize="lg"
          variant="dismiss"
          label={isCollapsed ? "Expand sidebar" : "Collapse sidebar"}
          aria-expanded={!isCollapsed}
          className={styles.collapseButton}
          onClick={onToggleCollapsed}
        />
      </div>

      <nav className={styles.navigation} aria-label="Main">
        {navigationGroups.map((navigationGroup) => (
          <div key={navigationGroup.id} className={styles.group}>
            {navigationGroup.label && (
              <p className={styles.groupLabel} id={`nav-group-${navigationGroup.id}`}>
                {navigationGroup.label}
              </p>
            )}
            <ul
              className={styles.itemList}
              aria-labelledby={
                navigationGroup.label ? `nav-group-${navigationGroup.id}` : undefined
              }
            >
              {navigationGroup.items.map((navigationItem) => (
                <li key={navigationItem.id}>
                  <NavLink
                    to={navigationItem.path}
                    title={isCollapsed ? navigationItem.label : undefined}
                    className={({ isActive }) =>
                      joinClassNames(styles.navItem, isActive && styles.navItemActive)
                    }
                  >
                    <Icon name={navigationItem.icon} size="2xl" />
                    <span className={styles.navLabel}>{navigationItem.label}</span>
                  </NavLink>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </nav>

      {user && (
        <div className={styles.account} ref={accountRef}>
          <button
            type="button"
            className={styles.userFooter}
            aria-label="Account menu"
            aria-controls="account-menu"
            aria-expanded={isAccountMenuOpen}
            onClick={() => setIsAccountMenuOpen((isOpen) => !isOpen)}
          >
            <span className={styles.avatar} aria-hidden="true">
              {getInitials(user.name)}
            </span>
            <span className={styles.userText}>
              <span className={styles.userName}>{user.name}</span>
              {roleLabel && <span className={styles.userRole}>{roleLabel}</span>}
            </span>
            <Icon name="chevron-down" size="md" className={styles.accountChevron} />
          </button>
          {isAccountMenuOpen && (
            <div className={styles.accountMenu} id="account-menu">
              <div className={styles.accountMenuIdentity}>
                <span className={styles.accountMenuName}>{user.name}</span>
                <span className={styles.accountMenuEmail}>{user.email}</span>
              </div>
              {authConfig.enableAccessTestMode && testProfile && (
                <button
                  type="button"
                  className={styles.accountMenuItem}
                  onClick={() => navigate(ROUTE_PATHS.accessMode)}
                >
                  Switch role preview
                </button>
              )}
              <button
                type="button"
                className={styles.accountMenuItem}
                disabled={isSigningOut}
                onClick={() => void signOut()}
              >
                <Icon name="power" size="md" />
                {isSigningOut ? "Signing out…" : "Sign out"}
              </button>
            </div>
          )}
        </div>
      )}
    </aside>
  );
}
