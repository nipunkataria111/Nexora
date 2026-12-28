import type { SessionUser } from "./types";

/**
 * The role label for the account footer: the roles the backend assigned to this user in the project
 * that is currently selected. A platform administrator who is not a member of that project is shown
 * the system role the backend reported. Nothing here is hard-coded: every name comes from `GET /me`.
 */
export function roleLabelForProject(user: SessionUser, projectId: string | null): string {
  const projectRoles =
    user.assignedProjects.find((project) => project.projectId === projectId)?.roleNames ?? [];
  if (projectRoles.length > 0) return projectRoles.join(", ");
  return user.isAdmin ? user.roleLabel : "";
}
