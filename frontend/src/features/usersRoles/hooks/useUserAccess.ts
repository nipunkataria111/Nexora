import { useCallback, useEffect, useMemo, useState } from "react";
import { loadAuthorization } from "../../../authorization/authorizationSlice";
import { useAuth } from "../../../auth/useAuth";
import { useAppDispatch, useAppSelector } from "../../../store/hooks";
import { toastShown } from "../../notifications";
import { fetchProjects } from "../../projects/api/projectsApi";
import type { ProjectSummary } from "../../projects/types";
import { fetchUserProjectRoles, removeUserProjectRole } from "../api/userRolesApi";
import { addUserToProject, fetchUserProjectIds, removeUserFromProject } from "../api/usersApi";
import { loadRoles, loadUsers, selectRoles } from "../store/usersRolesSlice";
import type { ApplicationUserRecord, ProjectRoleAssignment } from "../types";
import { describeUser, pluralize } from "../usersRolesLabels";
import { notifyFailure, toFailure } from "./notifyFailure";

type LoadState =
  | { status: "loading" }
  | { status: "ready"; assignments: ProjectRoleAssignment[] }
  | { status: "failed"; message: string };

/**
 * One user's project access: their roles per project (from `AdminUserRoles`, so role ids are
 * known), the roles and projects that can still be added, and the operations that change them.
 * Every change reloads the user's data, so concurrent edits by another administrator show up.
 */
export function useUserAccess(user: ApplicationUserRecord) {
  const dispatch = useAppDispatch();
  const { user: currentUser } = useAuth();
  const roles = useAppSelector(selectRoles);
  const [loadState, setLoadState] = useState<LoadState>({ status: "loading" });
  const [reloadCount, setReloadCount] = useState(0);
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [isBusy, setIsBusy] = useState(false);
  const { subject } = user;

  useEffect(() => {
    void dispatch(loadRoles());
    // Names are cosmetic: without them a project is shown by its id.
    fetchProjects()
      .then(setProjects)
      .catch(() => setProjects([]));
  }, [dispatch]);

  useEffect(() => {
    const controller = new AbortController();
    async function loadAssignments() {
      try {
        const projectIds = await fetchUserProjectIds(subject, controller.signal);
        const assignments = await Promise.all(
          projectIds.map(async (projectId) => ({
            projectId,
            roles: await fetchUserProjectRoles(subject, projectId, controller.signal),
          })),
        );
        setLoadState({ status: "ready", assignments });
      } catch (thrown) {
        if (controller.signal.aborted) return;
        setLoadState({ status: "failed", message: toFailure(thrown).message });
      }
    }
    void loadAssignments();
    return () => controller.abort();
  }, [subject, reloadCount]);

  const reload = useCallback(() => {
    setLoadState({ status: "loading" });
    setReloadCount((count) => count + 1);
  }, []);

  /** Re-reads this user's access, the user list, and (for the signed-in user) their own access. */
  const refreshAfterChange = useCallback(() => {
    setReloadCount((count) => count + 1);
    void dispatch(loadUsers());
    if (currentUser && currentUser.email.toLowerCase() === user.email.toLowerCase()) {
      void dispatch(loadAuthorization());
    }
  }, [currentUser, dispatch, user.email]);

  /** Runs one change with the busy flag, a success toast, and a reload whether or not it worked. */
  async function runChange(change: () => Promise<string>): Promise<boolean> {
    setIsBusy(true);
    try {
      dispatch(toastShown(await change(), "success"));
      return true;
    } catch (thrown) {
      notifyFailure(dispatch, thrown);
      return false;
    } finally {
      refreshAfterChange();
      setIsBusy(false);
    }
  }

  const userName = describeUser(user);

  /**
   * Several roles in one request: the backend adds the missing ones in a single transaction, so
   * either all of them are assigned or none is.
   */
  function assignRoles(projectId: string, roleIds: readonly string[]) {
    return runChange(async () => {
      await addUserToProject(subject, projectId, roleIds);
      return `${pluralize(roleIds.length, "role")} assigned to ${userName}.`;
    });
  }

  function removeRole(projectId: string, roleId: string, roleName: string) {
    return runChange(async () => {
      await removeUserProjectRole(subject, projectId, roleId);
      return `${roleName} was removed from ${userName}.`;
    });
  }

  function addToProject(projectId: string, roleIds: readonly string[]) {
    return runChange(async () => {
      await addUserToProject(subject, projectId, roleIds);
      return `${userName} was added to the project.`;
    });
  }

  function removeFromProject(projectId: string) {
    return runChange(async () => {
      await removeUserFromProject(subject, projectId);
      return `${userName} was removed from the project.`;
    });
  }

  const projectNames = useMemo(
    () => new Map(projects.map((project) => [project.id, project.name])),
    [projects],
  );

  return {
    loadState,
    reload,
    isBusy,
    availableRoles: roles.items,
    rolesStatus: roles.status,
    projects,
    projectNames,
    assignRoles,
    removeRole,
    addToProject,
    removeFromProject,
  };
}
